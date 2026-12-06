"""工作流图校验（FR-029）：并行 / 汇聚节点的结构规则，以及分支内节点的前驱计算。

两个纯函数、不依赖引擎，保存（POST / PUT）、编辑器测试运行、正式运行前都调用 validate_graph；
build_workflow 也会调用一次兜底（定时任务等没有调用方接 400 的路径按 failed 落库）。
不含并行节点的图永远通过：规则只针对 parallel / join。
"""
from collections import defaultdict

# 分支是线性链，只允许这五类节点；condition / loop / human_review / parallel / join 都会改变控制流，不进分支
BRANCH_ALLOWED_TYPES = {"agent", "tool", "kb_retrieval", "code", "http"}


def _index(graph: dict) -> tuple[dict[str, dict], dict[str, list[str]], dict[str, list[str]]]:
    nodes = {n["id"]: n for n in (graph.get("nodes") or []) if n.get("id")}
    out_edges: dict[str, list[str]] = defaultdict(list)
    in_edges: dict[str, list[str]] = defaultdict(list)
    for e in graph.get("edges") or []:
        src, dst = e.get("from"), e.get("to")
        if src in nodes and dst in nodes:
            out_edges[src].append(dst)
            in_edges[dst].append(src)
    return nodes, out_edges, in_edges


def _walk_branch(first: str, nodes: dict[str, dict], out_edges: dict[str, list[str]]) -> tuple[list[str], str | None]:
    """从分支首节点沿唯一出边走到 join。返回 (分支内节点 id 列表, 汇聚节点 id)；走不到 join（分叉、断头、成环）时为 None。"""
    chain: list[str] = []
    seen: set[str] = set()
    current = first
    while current in nodes and current not in seen:
        if nodes[current].get("type") == "join":
            return chain, current
        seen.add(current)
        chain.append(current)
        nexts = out_edges.get(current) or []
        if len(nexts) != 1:
            return chain, None
        current = nexts[0]
    return chain, None


def _branches(graph: dict) -> tuple[dict[str, dict], dict[str, list[str]], dict[str, list[tuple[list[str], str | None]]]]:
    """每个 parallel 节点的分支：{parallel_id: [(分支节点链, join_id 或 None), ...]}。"""
    nodes, out_edges, in_edges = _index(graph)
    result: dict[str, list[tuple[list[str], str | None]]] = {}
    for pid, node in nodes.items():
        if node.get("type") == "parallel":
            result[pid] = [_walk_branch(first, nodes, out_edges) for first in out_edges.get(pid, [])]
    return nodes, in_edges, result


def _declared(node: dict, field: str) -> list:
    """读一个节点的声明字段；结构或内容不合法时抛出 BizError，由 _validate_io_declarations 汇总成错误文本。"""
    from app.workflow.io_contract import _parse_list, WorkflowOutput, WorkflowVariable  # 局部导入：io_contract 不反向依赖本模块

    # 注意这里是"单条声明"的模型：_parse_list 逐条校验数组元素，传整份 Config 会把 name/type 判成多余字段
    model = WorkflowVariable if node.get("type") == "start" else WorkflowOutput
    return _parse_list(node.get("config"), model, field)


def _validate_io_declarations(graph: dict) -> list[str]:
    """输入输出声明（docs/15 WF-04）：变量名 / 输出名合法且不重名。

    多个开始节点声明同名变量会让 {{start.x}} 指代不清，直接拒绝；
    结束节点输出重名会让响应里的键被覆盖，同样拒绝。声明本身写坏（不是数组、变量名不合法）也算错误，
    保存时就该拦下，而不是运行到一半才失败。
    """
    from app.core.exceptions import BizError

    errors: list[str] = []
    for node_type, field_name, what in (("start", "variables", "输入变量"), ("end", "outputs", "输出")):
        seen: set[str] = set()
        for node in (graph or {}).get("nodes") or []:
            if node.get("type") != node_type:
                continue
            try:
                declared = _declared(node, field_name)
            except BizError as e:
                errors.append(f"节点 {node.get('id')} 的{what}声明不合法：{e.detail}")
                continue
            for item in declared:
                if item.name in seen:
                    errors.append(f"{what} {item.name} 重名")
                seen.add(item.name)
    return errors


def _validate_loop_and_condition_config(graph: dict) -> list[str]:
    """校验循环次数与条件表达式（docs/06 第 9 条：服务端是唯一权威）。

    循环次数：前端把「循环次数」输入框限成 1～100，但那只是体验层 —— 直接调接口或改旧图都能
    写进任意值，无上限的循环会把工作流跑成死循环占住执行线程。这里按 LOOP_MAX_ITERATIONS 兜住。

    条件表达式：保存时就按求值器同一套规则校验语法，写错的表达式不该等运行时才发现
    （运行时会按 false 处理并记 WARN，用户只看到分支永远走另一边）。
    """
    from app.config import settings
    from app.workflow.safe_eval import ConditionSyntaxError, validate_expression

    errors: list[str] = []
    for node in (graph or {}).get("nodes") or []:
        node_type = node.get("type")
        config = node.get("config") or {}
        if node_type == "loop":
            count = config.get("count", 1)
            if not isinstance(count, int) or isinstance(count, bool):
                errors.append(f"循环节点 {node.get('id')} 的循环次数必须是整数")
            elif count < 1 or count > settings.LOOP_MAX_ITERATIONS:
                errors.append(f"循环节点 {node.get('id')} 的循环次数须在 1～{settings.LOOP_MAX_ITERATIONS} 之间（当前 {count}）")
        expr = config.get("expression")
        if isinstance(expr, str) and expr.strip():
            try:
                validate_expression(expr)
            except ConditionSyntaxError as e:
                errors.append(f"节点 {node.get('id')} 的条件表达式不合法：{e}")
    return errors


# 有分支值的出边（2026-12-06）：来源节点类型 → (中文名, 允许的分支值, 未填分支值时按哪个算)。
# 引擎 build_workflow 按同一张表路由（edge_branch），前端连线面板的下拉选项与它一一对应。
BRANCH_VALUES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "condition": ("条件节点", ("true", "false"), "true"),
    "loop": ("循环节点", ("loop", "exit"), "loop"),
    "human_review": ("审核节点", ("approved", "rejected"), "approved"),
}


def edge_branch(edge: dict, source_type: str) -> str:
    """出边的分支值：未填（None / 空串）按该类节点的默认分支算。"""
    return edge.get("when") or BRANCH_VALUES[source_type][2]


def _validate_branch_edges(graph: dict) -> list[str]:
    """条件 / 循环 / 人工审核节点的出边分支值（2026-12-06，docs/15 WF-11）。

    拼错或重复的分支值都不报错地偏离画图人的本意，必须保存时拦下：
    - 拼错（条件写成 True、审核写成 reject）：路由时找不到这个键，LangGraph 抛 KeyError 让整条运行失败，
      审核节点更糟 —— 拼错的驳回分支被当成通过分支；
    - 重复（条件节点两条出边都没填分支值，都按 true 算）：路由表里后一条覆盖前一条，一个分支静默消失。
    少画的分支不算错：引擎把它接到流程结束（只画 true 的条件、不画 exit 的循环都是常见写法）；
    但循环节点必须画 loop 分支，没有循环体的循环没有意义。
    审核节点没画驳回分支时出边照旧直连（可多条，驳回则终止流程）；画了驳回就按结论二选一，两种分支各最多一条。
    """
    errors: list[str] = []
    types = {n.get("id"): n.get("type") for n in (graph or {}).get("nodes") or [] if n.get("type") in BRANCH_VALUES}
    values: dict[str, list[str]] = defaultdict(list)
    for e in (graph or {}).get("edges") or []:
        if e.get("from") in types:
            values[e.get("from")].append(edge_branch(e, types[e.get("from")]))
    for nid, ntype in types.items():
        name, allowed, default = BRANCH_VALUES[ntype]
        got = values.get(nid, [])
        bad = [w for w in got if w not in allowed]
        if bad:
            errors.append(f"{name} {nid} 的出边分支只能是 {' / '.join(allowed)}，收到 {bad[0]!r}")
            continue
        if ntype == "human_review":
            if got.count("rejected") > 1:
                errors.append(f"审核节点 {nid} 最多只能有一条驳回（rejected）出边")
            if "rejected" in got and got.count("approved") > 1:
                errors.append(f"审核节点 {nid} 画了驳回分支时，通过分支最多一条")
            continue
        for value in allowed:
            if got.count(value) > 1:
                errors.append(f"{name} {nid} 有 {got.count(value)} 条 {value} 分支（没填分支值的连线按 {default} 算），每个分支只能连一条")
        if ntype == "loop" and "loop" not in got:
            errors.append(f"循环节点 {nid} 缺少 loop 分支（循环体）")
    return errors


def validate_graph(graph: dict) -> list[str]:
    """返回错误文本列表（空列表即通过），规则见 11-差距补齐PRD 4.5.3。"""
    errors: list[str] = []
    errors.extend(_validate_io_declarations(graph))
    errors.extend(_validate_loop_and_condition_config(graph))
    errors.extend(_validate_branch_edges(graph))
    nodes, in_edges, branches = _branches(graph)
    tail_owner: dict[str, str] = {}  # 分支末节点 id → 所属 parallel id，供汇聚节点入边校验
    for pid, chains in branches.items():
        if len(chains) < 2:
            errors.append(f"并行节点 {pid} 至少需要 2 条分支")
        joins: set[str | None] = set()
        for chain, join_id in chains:
            for nid in chain:
                ntype = nodes[nid].get("type")
                if ntype not in BRANCH_ALLOWED_TYPES:
                    errors.append(f"并行分支内不支持 {ntype} 节点（{nid}）")
                ref = str((nodes[nid].get("config") or {}).get("input_ref") or "").strip()
                if ref in ("{{output}}", "output"):
                    errors.append(f"并行分支内的节点 {nid} 不能引用 {{{{output}}}}")
            joins.add(join_id)
            if chain and join_id:
                tail_owner[chain[-1]] = pid
        if chains and (len(joins) != 1 or None in joins):
            errors.append(f"并行节点 {pid} 的分支必须汇聚到同一个汇聚节点")
    for jid, node in nodes.items():
        if node.get("type") != "join":
            continue
        preds = in_edges.get(jid, [])
        owners = {tail_owner.get(p) for p in preds}
        if len(preds) < 2 or None in owners or len(owners) != 1:
            errors.append(f"汇聚节点 {jid} 的入边必须全部来自同一个并行节点且不少于 2 条")
    return errors


def branch_predecessors(graph: dict) -> dict[str, str]:
    """分支内每个节点的默认输入来源：首节点 → parallel 节点，其余 → 本分支上一节点。分支外的节点不在结果里。"""
    _, _, branches = _branches(graph)
    predecessors: dict[str, str] = {}
    for pid, chains in branches.items():
        for chain, _join in chains:
            prev = pid
            for nid in chain:
                predecessors[nid] = prev
                prev = nid
    return predecessors


def join_predecessors(graph: dict) -> dict[str, list[str]]:
    """每个 join 节点的入边来源（各分支末节点），供引擎按列表连边与收集输出；顺序按边定义顺序。"""
    _, in_edges, _ = _branches(graph)
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    return {jid: list(in_edges.get(jid, [])) for jid, n in nodes.items() if n.get("type") == "join"}
