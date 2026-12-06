"""技能进系统提示（docs/17 §4.2）：对话（services/chat_service）与工作流智能体节点（workflow/engine）共用。

2026-12-06 从 services/skill_service 与 chat_service 下沉到这里：工作流的智能体节点要和对话装配出同一份系统提示，
而 workflow/ 不能导入 services/（docs/06 第 1 节）。技能的增删改、资源文件仍在 services/skill_service。
"""
from sqlalchemy.orm import Session

from app.db.models import Skill


def enabled_skills(db: Session, skill_ids: list) -> list[Skill]:
    """装配用：取出启用的技能行，顺序按传入的 skill_ids（与装配页里的排列一致，目录稳定）。

    停用的技能不装配 —— 停用是"暂时不给模型用"，绑定关系保留，重新启用即恢复。
    """
    if not skill_ids:
        return []
    rows = db.query(Skill).filter(Skill.id.in_(skill_ids), Skill.is_enabled.is_(True)).all()
    by_id = {s.id: s for s in rows}
    return [by_id[i] for i in skill_ids if i in by_id]


def catalog_text(skills: list[Skill]) -> str:
    """「可用技能」目录：一行一个 name: description，告诉模型有哪些手册可查。

    只放 name 与 description（渐进式披露的第 1 层，约 100 token/个），正文等模型真要用时
    再调 load_skill 取 —— 绑十个技能也不会把上下文占满。
    """
    if not skills:
        return ""
    lines = "\n".join(f"- {s.name}：{s.description}" for s in skills)
    return (
        "【可用技能】以下是你可以在需要时加载的操作手册。"
        "遇到对应任务时先调 load_skill(name) 取正文，按里面的步骤做；不要凭记忆猜流程。\n" + lines
    )


def always_on_text(skills: list[Skill]) -> str:
    """常驻技能的正文：always_on 的技能每轮都要用到（如输出格式约定），直接拼进系统提示。"""
    bodies = [f"【技能 {s.name}】\n{s.content}" for s in skills if s.always_on]
    return "\n\n".join(bodies)


def skills_block(skills: list) -> str:
    """技能进系统提示的两段文本：常驻正文在前、目录在后，都没有时返回空串。

    顺序有意为之：always_on 是"每轮都要遵守的规则"，模型对提示词开头更敏感；
    目录放后面，它是"还有哪些手册可查"的索引，属于按需参考。

    目录只列**非** always_on 的技能：常驻的正文已经在上面了，再列一次会让模型以为要去 load_skill，
    白白多一次工具调用与一轮 token。
    """
    if not skills:
        return ""
    on_demand = [s for s in skills if not s.always_on]
    parts = [always_on_text(skills), catalog_text(on_demand)]
    body = "\n\n".join(p for p in parts if p)
    return ("\n\n" + body) if body else ""
