"""检索审计降噪（docs/15 OP-18）：没绑知识库的对话不写 rag_retrieve，提问只留前 200 字。

此前每一轮对话都写一条 rag_retrieve（没绑知识库也写），审计表被"没有检索的检索记录"淹没，
而且把每句提问的全文长期存进了审计表。
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.db.models import AuditLog, User
from app.db.session import SessionLocal
from app.services import chat_runner
from app.services.chat_service import ChatContext


def _ctx(kb_searched: bool) -> ChatContext:
    return ChatContext(model=None, llm=None, tools=[], system_prompt="", citations=[], history_messages=[], kb_searched=kb_searched)


def _audits(db, agent_id: int) -> list[AuditLog]:
    return db.query(AuditLog).filter(AuditLog.action == "rag_retrieve", AuditLog.resource_id == agent_id).all()


def test_retrieval_audit_only_when_kb_searched_and_query_truncated():
    db = SessionLocal()
    agent_id = 2_000_000_000 + uuid.uuid4().int % 100_000_000  # 不存在的智能体 id：只用来圈定这条用例写的审计
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        turn = SimpleNamespace(message="问" * 300, user_id=admin.id, agent_id=agent_id)
        chat_runner._audit_retrieval(db, turn, _ctx(kb_searched=False), ip=None)
        assert _audits(db, agent_id) == [], "没绑知识库的对话不应写检索审计"

        chat_runner._audit_retrieval(db, turn, _ctx(kb_searched=True), ip=None)
        rows = _audits(db, agent_id)
        assert len(rows) == 1 and rows[0].detail["query"] == "问" * chat_runner.RETRIEVAL_AUDIT_QUERY_CHARS
    finally:
        db.query(AuditLog).filter(AuditLog.action == "rag_retrieve", AuditLog.resource_id == agent_id).delete(synchronize_session=False)
        db.commit()
        db.close()
