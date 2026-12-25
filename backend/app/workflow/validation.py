"""工作流图校验（FR-029）：并行 / 汇聚节点的结构规则，以及分支内节点的前驱计算。

两个纯函数、不依赖引擎，保存（POST / PUT）、编辑器测试运行、正式运行前都调用 validate_graph；
build_workflow 也会调用一次兜底（定时任务等没有调用方接 400 的路径按 failed 落库）。
不含并行节点的图永远通过：规则只针对 parallel / join。
"""
from collections import defaultdict

from app.workflow import classifier

# 分支是线性链，只允许这五类节点；condition / classifier / loop / human_review / parallel / join 都会改变控制流，不进分支
BRANCH_ALLOWED_TYPES = {"agent", "tool", "kb_retrieval", "code", "http"}

# 图规模上限：编辑器里画的图远小于这个数。规则大多是"节点 × 连线"的遍历，
# 不设上限时一个手写的超大请求就能把一次校验（以及保存、发布）跑满 CPU
MAX_GRAPH_NODES = 500
MAX_GRAPH_EDGES = 2000

# 画布注释（docs/15 WF-20）：存在 graph.notes 里，与 nodes 分开 —— 执行、校验、节点计数都只读 nodes / edges，
# 天然看不到它，不用处处记得跳过
MAX_GRAPH_NOTES = 50
NOTE_TEXT_MAX = 1000

# 节点名称（docs/15 WF-08）：画布上给人看的名字，存在节点的 title 上，可以不填。图里不重名，变量选择器与报错才指得清是哪一个。
# 与 run_nodes.node_title 的列宽一致
NODE_TITLE_MAX = 32


def node_title(node: dict) -> str | None:
    """节点名称；没起名字（或直接调接口传了别的类型）为 None。"""
    title = node.get("title")
    return title.strip() or None if isinstance(title, str) else None


def node_label(node: dict) -> str:
    """报错里怎么称呼一个节点：起了名字用「名字」，没起名字用编号。"""
    title = node_title(node)
    return f"「{title}」" if title else str(node.get("id"))


def _labels(graph: dict) -> dict:
    return {n.get("id"): node_label(n) for n in (graph or {}).get("nodes") or []}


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
                errors.append(f"节点 {node_label(node)} 的{what}声明不合法：{e.detail}")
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
                errors.append(f"循环节点 {node_label(node)} 的循环次数必须是整数")
            elif count < 1 or count > settings.LOOP_MAX_ITERATIONS:
                errors.append(f"循环节点 {node_label(node)} 的循环次数须在 1～{settings.LOOP_MAX_ITERATIONS} 之间（当前 {count}）")
        expr = config.get("expression")
        if isinstance(expr, str) and expr.strip():
            try:
                validate_expression(expr)
            except ConditionSyntaxError as e:
                errors.append(f"节点 {node_label(node)} 的条件表达式不合法：{e}")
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
    labels = _labels(graph)
    for nid, ntype in types.items():
        name, allowed, default = BRANCH_VALUES[ntype]
        got = values.get(nid, [])
        bad = [w for w in got if w not in allowed]
        if bad:
            errors.append(f"{name} {labels[nid]} 的出边分支只能是 {' / '.join(allowed)}，收到 {bad[0]!r}")
            continue
        if ntype == "human_review":
            if got.count("rejected") > 1:
                errors.append(f"审核节点 {labels[nid]} 最多只能有一条驳回（rejected）出边")
            if "rejected" in got and got.count("approved") > 1:
                errors.append(f"审核节点 {labels[nid]} 画了驳回分支时，通过分支最多一条")
            continue
        for value in allowed:
            if got.count(value) > 1:
                errors.append(f"{name} {labels[nid]} 有 {got.count(value)} 条 {value} 分支（没填分支值的连线按 {default} 算），每个分支只能连一条")
        if ntype == "loop" and "loop" not in got:
            errors.append(f"循环节点 {labels[nid]} 缺少 loop 分支（循环体）")
    return errors


def _validate_classifiers(graph: dict) -> list[str]:
    """问题分类节点（docs/15 WF-15）：类别声明写坏了，或连线的分支值对不上类别，保存时就拦。

    分支值是类别编号，每个节点不同，所以不进 BRANCH_VALUES。连线没写分支值也算错：不像条件节点有公认的默认分支，
    猜成任何一个类别都会悄悄分错。报错里用类别名，编号是系统生成的，人看不懂。
    """
    errors: list[str] = []
    edges = (graph or {}).get("edges") or []
    for node in (graph or {}).get("nodes") or []:
        if node.get("type") != "classifier":
            continue
        label = node_label(node)
        problems = classifier.config_errors(node.get("config"))
        if problems:
            errors.extend(f"问题分类节点 {label}：{p}" for p in problems)
            continue
        names = classifier.branch_names(node.get("config"))
        got = [str(e.get("when") or "") for e in edges if e.get("from") == node.get("id")]
        if any(w not in names for w in got):
            errors.append(f"问题分类节点 {label} 有连线没有指明类别，或指向已经删掉的类别，请重新连")
        errors.extend(f"问题分类节点 {label} 的「{name}」有 {got.count(value)} 条连线，每个类别只能连一条"
                      for value, name in names.items() if got.count(value) > 1)
    return errors


def _validate_error_handling(graph: dict) -> list[str]:
    """动作节点的失败处理配置（docs/15 WF-10）：取值越界、类型不对、选了默认输出却没给值都是结构错误。

    解析规则只有一份（error_policy.parse_error_handling，运行时同一套），这里只把 BizError 收成清单；
    非动作节点上的 error_handling 按"忽略"处理，不报错（编辑器也不显示）。
    """
    from app.core.exceptions import BizError
    from app.workflow.error_policy import parse_error_handling

    errors: list[str] = []
    for node in (graph or {}).get("nodes") or []:
        try:
            parse_error_handling(node.get("type"), node.get("config") or {}, node_label(node))
        except BizError as e:
            errors.append(str(e.detail))
    return errors


def _validate_error_branch_edges(graph: dict) -> list[str]:
    """失败分支（when=error）的连线规则（docs/15 WF-10），与条件 / 循环 / 审核的分支规则互不重叠。

    - error 边只能出现在 on_error=branch 的动作节点上：别的节点画了它也永远不会被走到，静默失效；
    - on_error=branch 的节点必须有且只有一条失败分支、至多一条普通出边：少画一条就永远走不到那一侧；
    - 并行分支内的节点不支持失败分支：分支链必须线性汇聚到同一个汇聚节点，多一路出口会破坏汇聚结构。
    """
    from app.core.exceptions import BizError
    from app.workflow.error_policy import parse_error_handling

    nodes = {n.get("id"): n for n in (graph or {}).get("nodes") or [] if n.get("id")}
    branch_ids: set[str] = set()
    errors: list[str] = []
    for nid, node in nodes.items():
        try:
            policy = parse_error_handling(node.get("type"), node.get("config") or {}, nid)
        except BizError:
            continue  # 配置本身的错误由 _validate_error_handling 报，这里不重复
        if policy is not None and policy.on_error == "branch":
            branch_ids.add(nid)
    labels = _labels(graph)
    inside_parallel = set(branch_predecessors(graph))
    for nid in branch_ids:
        if nid in inside_parallel:
            errors.append(f"节点 {labels[nid]} 在并行分支内，不支持失败分支（on_error=branch），请改用默认输出")
    outgoing: dict[str, list[dict]] = defaultdict(list)
    for e in (graph or {}).get("edges") or []:
        outgoing[e.get("from")].append(e)
    # 一条出边都没有的失败分支节点也要查：只遍历 outgoing 会漏掉它，运行时失败一路落到 END、整条运行按成功收尾
    for src in list(outgoing) + sorted(branch_ids - set(outgoing), key=str):
        es = outgoing.get(src, [])
        label = labels.get(src, src)  # 连线的起点可能已经不在图里，那时只有编号可用
        error_edges = [e for e in es if e.get("when") == "error"]
        if error_edges and src not in branch_ids:
            errors.append(f"节点 {label} 有失败分支（when=error）连线，但它没有配置「失败时走失败分支」")
            continue
        if src not in branch_ids:
            continue
        normal = [e for e in es if e.get("when") != "error"]
        if len(error_edges) > 1:
            errors.append(f"节点 {label} 有 {len(error_edges)} 条失败分支（error）连线，只能有一条")
        if not error_edges:
            errors.append(f"节点 {label} 配置了走失败分支，但缺少失败分支（when=error）连线")
        if len(normal) > 1:
            errors.append(f"节点 {label} 配置了走失败分支时，普通出边最多一条（当前 {len(normal)} 条）")
        bad = [e.get("when") for e in normal if e.get("when") not in (None, "", "ok")]
        if bad:
            errors.append(f"节点 {label} 的出边分支值只能是 ok（成功）或 error（失败分支），收到 {bad[0]!r}")
    return errors


def _is_ref(value) -> bool:
    """节点 id / 连线端点能当字典键用：缺省，或字符串 / 整数（存量图里有整数 id）。"""
    return value is None or (isinstance(value, (str, int)) and not isinstance(value, bool))


def graph_shape_errors(graph) -> list[str]:
    """图的基本形状：nodes / edges 是数组且每项是对象、节点 config 是对象、id 与端点可作键、规模不超上限。

    其余规则都假定形状正确（直接取 node["config"].get(...)、拿 id 当字典键）：直接调接口传来的畸形数据
    曾让保存与校验接口 500。形状不对时调用方只报这里的错误、不再往下跑，得到 400 而不是 500。
    """
    if not isinstance(graph, dict):
        return ["图必须是对象"]
    nodes, edges = graph.get("nodes"), graph.get("edges")
    errors = [f"{name} 必须是数组" for name, value in (("nodes", nodes), ("edges", edges))
              if value is not None and not isinstance(value, list)]
    if errors:
        return errors
    nodes, edges = nodes or [], edges or []
    if len(nodes) > MAX_GRAPH_NODES:
        return [f"节点数 {len(nodes)} 超过上限 {MAX_GRAPH_NODES}"]
    if len(edges) > MAX_GRAPH_EDGES:
        return [f"连线数 {len(edges)} 超过上限 {MAX_GRAPH_EDGES}"]
    for i, node in enumerate(nodes, start=1):
        if not isinstance(node, dict):
            errors.append(f"第 {i} 个节点必须是对象")
        elif not _is_ref(node.get("id")):
            errors.append(f"第 {i} 个节点的 id 必须是字符串")
        elif node.get("config") is not None and not isinstance(node["config"], dict):
            errors.append(f"节点 {node.get('id') or i} 的 config 必须是对象")
        elif node.get("title") is not None and not isinstance(node["title"], str):
            errors.append(f"节点 {node.get('id') or i} 的名称必须是文本")
    for i, edge in enumerate(edges, start=1):
        if not isinstance(edge, dict):
            errors.append(f"第 {i} 条连线必须是对象")
        elif not (_is_ref(edge.get("from")) and _is_ref(edge.get("to"))):
            errors.append(f"第 {i} 条连线的 from / to 必须是节点 id")
    return errors + _note_errors(graph.get("notes"))


def _note_errors(notes) -> list[str]:
    """画布注释的形状与上限。它不参与执行，但会原样存库、进每个发布版本的快照，所以也要限住大小。"""
    if notes is None:
        return []
    if not isinstance(notes, list):
        return ["notes 必须是数组"]
    if len(notes) > MAX_GRAPH_NOTES:
        return [f"注释 {len(notes)} 条，超过上限 {MAX_GRAPH_NOTES}"]
    errors: list[str] = []
    for i, note in enumerate(notes, start=1):
        if not isinstance(note, dict) or not isinstance(note.get("id"), str) or not isinstance(note.get("text"), str):
            errors.append(f"第 {i} 条注释必须有文本类型的 id 与 text")
        elif len(note["text"]) > NOTE_TEXT_MAX:
            errors.append(f"第 {i} 条注释超过 {NOTE_TEXT_MAX} 个字")
    return errors


def _validate_titles(graph: dict) -> list[str]:
    """节点名称：不超长、图内不重名。没起名字的不检查（存量图都没有名字）。"""
    errors: list[str] = []
    seen: set[str] = set()
    for node in graph.get("nodes") or []:
        title = node_title(node)
        if title is None:
            continue
        if len(title) > NODE_TITLE_MAX:
            errors.append(f"节点名称「{title[:NODE_TITLE_MAX]}…」超过 {NODE_TITLE_MAX} 个字")
        if title in seen:
            errors.append(f"有多个节点叫「{title}」，名称不能重复")
        seen.add(title)
    return errors


def validate_graph(graph: dict) -> list[str]:
    """返回错误文本列表（空列表即通过），规则见 11-差距补齐PRD 4.5.3。形状不对时只返回形状错误。"""
    shape = graph_shape_errors(graph)
    if shape:
        return shape
    errors: list[str] = []
    errors.extend(_validate_titles(graph))
    errors.extend(_validate_io_declarations(graph))
    errors.extend(_validate_loop_and_condition_config(graph))
    errors.extend(_validate_branch_edges(graph))
    errors.extend(_validate_classifiers(graph))
    errors.extend(_validate_error_handling(graph))
    errors.extend(_validate_error_branch_edges(graph))
    errors.extend(_validate_parallel_structure(graph))
    return errors


def _validate_parallel_structure(graph: dict) -> list[str]:
    """并行 / 汇聚的结构规则（原有 validate_graph 的一部分，拆出来只为让完整性检查独立）。"""
    errors: list[str] = []
    nodes, in_edges, branches = _branches(graph)
    labels = _labels(graph)
    tail_owner: dict[str, str] = {}  # 分支末节点 id → 所属 parallel id，供汇聚节点入边校验
    for pid, chains in branches.items():
        if len(chains) < 2:
            errors.append(f"并行节点 {labels[pid]} 至少需要 2 条分支")
        joins: set[str | None] = set()
        for chain, join_id in chains:
            for nid in chain:
                ntype = nodes[nid].get("type")
                if ntype not in BRANCH_ALLOWED_TYPES:
                    errors.append(f"并行分支内不支持 {ntype} 节点（{labels[nid]}）")
                ref = str((nodes[nid].get("config") or {}).get("input_ref") or "").strip()
                if ref in ("{{output}}", "output"):
                    errors.append(f"并行分支内的节点 {labels[nid]} 不能引用 {{{{output}}}}")
            joins.add(join_id)
            if chain and join_id:
                tail_owner[chain[-1]] = pid
        if chains and (len(joins) != 1 or None in joins):
            errors.append(f"并行节点 {labels[pid]} 的分支必须汇聚到同一个汇聚节点")
    for jid, node in nodes.items():
        if node.get("type") != "join":
            continue
        preds = in_edges.get(jid, [])
        owners = {tail_owner.get(p) for p in preds}
        if len(preds) < 2 or None in owners or len(owners) != 1:
            errors.append(f"汇聚节点 {labels[jid]} 的入边必须全部来自同一个并行节点且不少于 2 条")
    return errors


# ===== 图完整性检查（docs/15 WF-03 / FR-076）=====
#
# 与 validate_graph 的分工：validate_graph 管**结构合法性**（并行汇聚、声明、分支值），
# 保存草稿就拦；这里管**完整性**（有没有开始 / 结束节点、能不能走到、有没有填必填项），
# 草稿允许半成品（半成品草稿要能存），但发布与试运行必须拦。
#
# 纯函数：不查库。引用的智能体 / 工具 / 知识库是否还在、是否启用，要查库，放在服务层
# （workflow_service.check_references），两边的结果合成一份清单。

# 各节点类型的必填项（config 键以 NodeConfigForm.tsx 与 engine.py 实际读取的为准）。
# 键名直接进错误文案（"缺少必填项 agent_id"），前端按它定位到节点。
REQUIRED_CONFIG: dict[str, tuple[str, ...]] = {
    "agent": ("agent_id",),
    "tool": ("tool_name",),
    "kb_retrieval": ("kb_id",),
    "http": ("url",),
    "code": ("code",),
    "condition": ("expression",),
    "classifier": ("model_id",),
}

# 这些类型没有必填项（或必填项由别的规则管），列出只是为了读代码时一眼看到全貌
_NO_REQUIRED = {"start", "end", "parallel", "join", "human_review"}


def _item(code: str, level: str, message: str, node_id: str | None = None,
          edge: dict | None = None) -> dict:
    """一条检查结果。node_id / edge 为空时不带这两个键（前端按有没有 node_id 决定能不能定位）。"""
    item: dict = {"code": code, "level": level, "message": message}
    if node_id:
        item["node_id"] = node_id
    if edge:
        item["edge"] = edge
    return item


def _reachable_from_starts(nodes: dict[str, dict], out_edges: dict[str, list[str]], start_ids: list[str]) -> set[str]:
    """从所有开始节点出发能走到的节点集合。

    允许有环（循环节点的回边形成环）：用 visited 集合防重复访问，走过就不再展开。
    """
    seen: set[str] = set()
    stack = list(start_ids)
    while stack:
        current = stack.pop()
        if current in seen or current not in nodes:
            continue
        seen.add(current)
        stack.extend(out_edges.get(current) or [])
    return seen


def check_graph_completeness(graph: dict) -> list[dict]:
    """图完整性检查（docs/15 WF-03）：返回问题清单，每项 {code, level, message, node_id?, edge?}。

    level 为 "error"（必须修，发布 / 试运行会拦）或 "warning"（提示，不拦）。
    纯函数、不查库：引用对象是否存在 / 是否启用由服务层查库后补 missing_reference。
    形状不对（graph_shape_errors）时返回空清单：那些错误由 validate_graph 报，这里的规则无从判断。
    """
    if graph_shape_errors(graph or {}):
        return []
    items: list[dict] = []
    nodes, out_edges, in_edges = _index(graph or {})
    edges = (graph or {}).get("edges") or []

    start_ids = [nid for nid, n in nodes.items() if n.get("type") == "start"]
    end_ids = {nid for nid, n in nodes.items() if n.get("type") == "end"}

    if not start_ids:
        items.append(_item("no_start", "error", "图里没有开始节点，流程无法启动"))
    if not end_ids:
        items.append(_item("no_end", "error", "图里没有结束节点，流程没有出口"))

    # 连线端点不存在：节点被删了但连线还在（前端会一起删，但接口直调 / 历史数据会留）
    for e in edges:
        src, dst = e.get("from"), e.get("to")
        if src not in nodes or dst not in nodes:
            missing = src if src not in nodes else dst
            items.append(_item("dangling_edge", "error", f"连线指向不存在的节点（{missing}）",
                               edge={"from": src, "to": dst}))

    # 从开始节点走不到的节点：孤立的节点永远不会被执行
    if start_ids:
        reachable = _reachable_from_starts(nodes, out_edges, start_ids)
        for nid, node in nodes.items():
            if nid in reachable:
                continue
            items.append(_item("unreachable_node", "error",
                               f"节点 {node_label(node)} 从开始节点走不到，永远不会被执行", node_id=nid))

    # 各类型节点的必填项
    for nid, node in nodes.items():
        ntype = str(node.get("type") or "")
        if ntype in _NO_REQUIRED:
            continue
        config = node.get("config") or {}
        for key in REQUIRED_CONFIG.get(ntype, ()):  # 未在表里的类型不查必填（start/end/parallel/join 已排除）
            value = config.get(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                items.append(_item("missing_required", "error",
                                   f"{ntype} 节点 {node_label(node)} 缺少必填项 {key}", node_id=nid))
        # 循环节点：次数与表达式都没有 = 循环体不会执行（引擎按 count 缺省 1 跑一次，仍要提示）
        if ntype == "loop":
            has_count = isinstance(config.get("count"), int) and not isinstance(config.get("count"), bool)
            expr = config.get("expression")
            has_expr = isinstance(expr, str) and bool(expr.strip())
            if not has_count and not has_expr:
                items.append(_item("missing_required", "error",
                                   f"循环节点 {node_label(node)} 没有循环次数也没有循环条件", node_id=nid))
        if ntype == "classifier":
            items.extend(_item("missing_required", "error", f"问题分类节点 {node_label(node)} {reason}", node_id=nid)
                         for reason in classifier.incomplete_reasons(config))

    # 非结束节点没有任何出边：流程会在这里结束（可能是画漏了出口）
    for nid, node in nodes.items():
        if node.get("type") == "end":
            continue
        if not out_edges.get(nid):
            items.append(_item("dead_end", "warning",
                               f"节点 {node_label(node)} 没有任何出边，流程会在这里结束", node_id=nid))

    # 少画的分支：条件节点没画 false、循环节点没画 exit —— 走到那个分支时流程直接结束。
    # 循环节点的 loop 分支缺失已经是结构错误（validate_graph 会报"缺少 loop 分支"），
    # 这里不再重复报一遍 warning —— 同一件事只说一次。
    for nid, node in nodes.items():
        ntype = node.get("type")
        if ntype not in ("condition", "loop"):
            continue
        got = {edge_branch(e, ntype) for e in edges if e.get("from") == nid}
        for value in BRANCH_VALUES[ntype][1]:
            if value in got or (ntype == "loop" and value == "loop"):
                continue
            items.append(_item("missing_branch", "warning",
                               f"{BRANCH_VALUES[ntype][0]} {node_label(node)} 没有画 {value} 分支，走到该分支时流程结束", node_id=nid))

    # 分类节点没连线的类别合成一条：十个类别一个都没连时不该刷出十一条提示
    for nid, node in nodes.items():
        if node.get("type") != "classifier" or not out_edges.get(nid):
            continue  # 一条线都没有的已经报过 dead_end
        got = {str(e.get("when") or "") for e in edges if e.get("from") == nid}
        missed = [name for value, name in classifier.branch_names(node.get("config")).items() if value not in got]
        if missed:
            items.append(_item("missing_branch", "warning",
                               f"问题分类节点 {node_label(node)} 的{'、'.join(f'「{m}」' for m in missed)}没有连线，分到这里时流程结束", node_id=nid))

    items.extend(_check_references(nodes, in_edges))
    return items


# 这些节点运行时不产生可引用的输出（开始节点的变量用 {{start.变量名}} 取，不按节点编号取）
_NO_OUTPUT_TYPES = {"start", "end", "condition", "loop"}


def references_of(node: dict) -> list[str]:
    """一个节点配置里写的全部变量引用（花括号里的那段）：输入引用、工具参数、结束节点的输出。"""
    def braced(text: str) -> bool:
        return text.startswith("{{") and text.endswith("}}") and text.count("{{") == 1

    config = node.get("config") or {}
    args, outputs = config.get("args"), config.get("outputs")
    # 输入引用与输出引用不带花括号引擎也认（_resolve_ref）；工具参数只有整串写成 {{...}} 才是引用，其余是普通文本
    raw = [config.get("input_ref")]
    raw += [o.get("ref") for o in outputs if isinstance(o, dict)] if isinstance(outputs, list) else []
    raw += [v for v in args.values() if isinstance(v, str) and braced(v.strip())] if isinstance(args, dict) else []
    texts = [r.strip() for r in raw if isinstance(r, str)]
    return [r for r in ((t[2:-2].strip() if braced(t) else t) for t in texts) if r]


def _check_references(nodes: dict[str, dict], in_edges: dict[str, list[str]]) -> list[dict]:
    """变量引用指得对不对（docs/15 WF-08）。指错了运行时不报错，只会取到空值接着往下跑，所以在这里说清楚。

    指向已删除的节点是 error（不可能取到值）；指向的节点不在上游、或它没有输出、或变量没声明是 warning。
    """
    items: list[dict] = []
    declared = {str(v.get("name") or "").strip() for n in nodes.values() if n.get("type") == "start"
                for v in ((n.get("config") or {}).get("variables") or []) if isinstance(v, dict)}
    for nid, node in nodes.items():
        refs = references_of(node)
        if not refs:
            continue
        upstream = _reachable_from_starts(nodes, in_edges, list(in_edges.get(nid) or []))
        for ref in dict.fromkeys(refs):
            first, _, rest = ref.partition(".")
            if first in ("input", "output"):
                continue
            if first == "start":
                name = rest.split(".")[0]
                if declared and name and name not in declared:
                    items.append(_item("undeclared_variable", "warning",
                                       f"节点 {node_label(node)} 引用了开始节点没有声明的变量 {name}，取到的会是空值", node_id=nid))
            elif first not in nodes:
                items.append(_item("broken_reference", "error",
                                   f"节点 {node_label(node)} 引用的节点 {first} 已经不在图里", node_id=nid))
            elif nodes[first].get("type") in _NO_OUTPUT_TYPES:
                items.append(_item("empty_reference", "warning",
                                   f"节点 {node_label(node)} 引用了 {node_label(nodes[first])}，这类节点没有输出，取到的会是空值", node_id=nid))
            elif first not in upstream:
                items.append(_item("empty_reference", "warning",
                                   f"节点 {node_label(node)} 引用了 {node_label(nodes[first])}，但它不在上游，取到的会是空值", node_id=nid))
    return items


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
