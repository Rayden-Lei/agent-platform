"""智能体回答前的知识库检索与参考片段装配：对话（services/chat_service）与工作流智能体节点（workflow/engine）共用。

2026-12-06 从 chat_service 下沉到这里：工作流的智能体节点此前只拿系统提示词调模型，不带智能体绑定的知识库，
同一个智能体在对话里答得出、放进工作流就答不出；而 workflow/ 不能导入 services/（docs/06 第 1 节），
共用的部分只能放在能力层。
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from app.rag.retriever import default_top_k, retrieve_with_stats
from app.runtime import chat_trace

# 检索并发的进程级闸门（见 retrieve_all）：同一时刻最多这么多 (库, 查询) 任务在跑。
# 取 8 = 单次请求的外层并发上限，保证单请求行为不变，只压住多请求叠加时的总量。
RETRIEVAL_SLOTS = threading.BoundedSemaphore(8)

# 有命中时的引用约束：只能依据片段作答并标注编号（证据绑定）
_CITED_HEADER = "【参考片段】只能依据下列片段作答，每条断言须标注片段编号 [n]，不得做超出材料的推测或跨片段拼接推导：\n"
_CITED_FOOTER = "\n\n约束：参考片段未覆盖的内容，如实回答『知识库中没有相关信息』，禁止编造。"
# 绑了知识库、这一轮却一条没检索到（docs/15 AG-07 / D-20 选 A）：注入"未命中"约束后照常调模型。
# 此前零命中时什么都不加，模型按自己的知识作答 —— 在说明书、制度这类库上就是编造；
# 而直接拒答又会误伤寒暄与常识问题，所以只要求"依赖知识库的问题如实说没找到"。
NO_HIT_NOTICE = ("【知识库检索】本轮未在知识库中检索到相关内容。若问题依赖知识库，请明确说明知识库中没有找到相关信息，"
                 "不得编造；寒暄与常识性问题可以正常回答。")


class Retrieval(NamedTuple):
    citations: list
    acl_rejected: int
    rerank_mode: str | None
    steps: list  # 每个 (知识库, 查询) 一条调用链步骤（chat_trace.retrieve_step），调试下发，线上暂不用
    # 检索不了的库（同一库多个查询只记一条）：[{kb_id, kb_name, reason}]，见 ChatContext.kb_unsearchable。
    # 不给默认值：可变默认值（[]）会被所有实例共享，这类坑在 NamedTuple 上尤其隐蔽
    kb_unsearchable: list


EMPTY_RETRIEVAL = Retrieval([], 0, None, [], [])


def retrieve_all(kb_ids: list, queries: list, role: str | None, kb_names: dict | None = None, kb_scope: list | None = None) -> Retrieval:
    """对每个 (知识库, 查询) 并行检索（各自开会话），按 (kb_id, chunk_id) 合并取最高分。
    kb_scope 是 API Key 的 kb_ids（Key 发起的对话才传，检索按 Key 的范围放行，见 retriever.kb_allows）。"""
    pairs = [(kb_id, q) for kb_id in kb_ids for q in queries]
    top_k = default_top_k()  # 每库召回条数是运行时参数（页面可改），一次请求内取一次保持一致
    kb_names = kb_names or {}

    def _one(pair):
        # 每个 (库, 查询) 任务都要先抢进程级槽位：外层线程池最多 8 个并发，而每个任务内部
        # 还会按关键词数再开最多 8 个线程（retriever 的关键词召回），两者相乘是 64 路 DB 连接
        # + 64 路 embedding 请求 —— 20 个知识库 × 3 个改写查询就能打满，随后所有人的首字节一起变慢。
        # 闸门放在任务粒度上（而不是整个请求一次），这样单个请求仍能跑满，多请求叠加时被压住总数。
        with RETRIEVAL_SLOTS:
            clock = chat_trace.Clock()
            result = retrieve_with_stats(pair[0], pair[1], top_k, role=role, kb_scope=kb_scope)
        return pair[0], result, chat_trace.retrieve_step(kb_names.get(pair[0], f"知识库 #{pair[0]}"), pair[1], result, clock)

    if len(pairs) == 1:
        results = [_one(pairs[0])]
    else:
        # 线程池只负责"别让单个请求串行"，真正的总闸门是 RETRIEVAL_SLOTS
        with ThreadPoolExecutor(max_workers=min(8, len(pairs))) as ex:
            results = list(ex.map(_one, pairs))
    merged: dict = {}
    acl_rejected = 0
    rerank_mode = None
    # 检索不了的库：以前只把 kb_unsearchable 丢在这里不合并，用户完全看不到"库坏了"（docs/09 已登记）。
    # 一个库可能有多个查询，按 kb_id 去重，只留第一条原因（同一库的不可检索原因必然相同）。
    unsearchable: dict = {}
    for kb_id, stats, _ in results:
        acl_rejected += stats["stats"].get("acl_rejected", 0)
        rerank_mode = stats["stats"].get("rerank_mode") or rerank_mode
        if stats["stats"].get("kb_unsearchable") and kb_id not in unsearchable:
            unsearchable[kb_id] = {"kb_id": kb_id, "kb_name": kb_names.get(kb_id) or f"知识库 #{kb_id}",
                                   "reason": stats["stats"]["kb_unsearchable"]}
        for item in stats["items"]:
            key = (kb_id, item["chunk_id"])
            if key not in merged or item["score"] > merged[key]["score"]:
                merged[key] = {"kb_id": kb_id, "chunk_id": item["chunk_id"], "doc_name": item["doc_name"], "content": item["content"], "score": item["score"]}
    citations = sorted(merged.values(), key=lambda x: -x["score"])[: top_k * len(kb_ids)]
    return Retrieval(citations, acl_rejected, rerank_mode, [step for _, _, step in results], list(unsearchable.values()))


def kb_context_block(citations: list) -> str:
    """绑了知识库时拼进系统提示的那一段：有命中给编号片段与引用约束，零命中给"未命中"约束。

    只在智能体绑了知识库、本轮确实检索过时调用；没绑知识库的智能体不加任何内容（调用方判断）。
    """
    if not citations:
        return NO_HIT_NOTICE
    return _CITED_HEADER + "\n".join(f"[{i + 1}] {c['content']}" for i, c in enumerate(citations)) + _CITED_FOOTER
