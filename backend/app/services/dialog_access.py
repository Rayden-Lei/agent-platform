"""谁能看对话原文（docs/15 D-14 选 B）：管理员看全部；开发者只看自己发起的，和自己创建的智能体（工作流）收到的。

为什么要收窄：开放分享链接与 API Key 之后，对话里会有外部访客的个人信息。负责人要能改进自己的智能体，
但不必让每个开发者都读到所有人的对话。运行的状态、耗时、用量、报错不属于对话内容，仍对全部开发者可见，排查故障不受影响。

所有会带出对话原文的出口都用这里的判定：对话日志、运行记录（列表、详情、关键词检索）、模型调用日志详情、反馈列表。
单独运行一个工作流（run_type=workflow）的输入输出不算对话，口径不变 —— 人工审核要看着内容才能批。
"""
from dataclasses import dataclass

from sqlalchemy import ColumnElement, or_, select, true
from sqlalchemy.orm import Session

from app.db.models import Agent, Conversation, Run, User, Workflow


@dataclass(frozen=True)
class Viewer:
    """看的人。只带判定要用的两项，可以安全地交给请求结束后才执行的导出生成器。"""

    user_id: int
    sees_all: bool


# 不收窄：给只会查到工作流运行的内部调用用（工作流自己的运行列表、API Key 查自己发起的运行），那些不算对话内容
UNRESTRICTED = Viewer(0, True)


def viewer_of(user: User) -> Viewer:
    return Viewer(user.id, user.role == "admin")


def _created_by(model: type[Agent] | type[Workflow], viewer: Viewer):
    return select(model.id).where(model.created_by == viewer.user_id)


def readable_conversations(viewer: Viewer) -> ColumnElement[bool]:
    """会话的过滤条件：能看哪些会话的内容。"""
    if viewer.sees_all:
        return true()
    return or_(Conversation.user_id == viewer.user_id, Conversation.agent_id.in_(_created_by(Agent, viewer)),
               Conversation.workflow_id.in_(_created_by(Workflow, viewer)))


def readable_runs(viewer: Viewer) -> ColumnElement[bool]:
    """运行的过滤条件：能看哪些运行的输入输出原文。模型对话没有智能体，只有发起人自己与管理员能看。"""
    if viewer.sees_all:
        return true()
    return or_(Run.run_type != "chat", Run.user_id == viewer.user_id, Run.agent_id.in_(_created_by(Agent, viewer)))


def hidden_run_ids(db: Session, viewer: Viewer, run_ids: list[int]) -> set[int]:
    """一批运行里不能看原文的那些 id，一次查询；管理员与空列表不查库。"""
    if viewer.sees_all or not run_ids:
        return set()
    readable = {row[0] for row in db.query(Run.id).filter(Run.id.in_(run_ids), readable_runs(viewer)).all()}
    return set(run_ids) - readable


def owns_agent(db: Session, viewer: Viewer, agent_id: int) -> bool:
    """能不能看这个智能体收到的对话内容。"""
    return viewer.sees_all or db.query(Agent.id).filter(Agent.id == agent_id, Agent.created_by == viewer.user_id).first() is not None
