"""Prompt 模板路由（FR-028）：模板的增删改查、版本历史、回滚、渲染预览与调试台。

本模块仅允许 admin / developer 角色访问，不接受 API Key（管理接口）。
"""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.v1.chat import DebugHistory, sse_stream
from app.config import settings
from app.core.batch import BatchIn, run_batch
from app.core.deps import require_roles
from app.core.pagination import PageParams, SortParams, page_params, sort_params
from app.core.prompt_render import VARIABLE_NAME_RE
from app.db.models import User
from app.db.session import get_db
from app.schemas import ModelParams
from app.services import agent_service, prompt_debug, prompt_template_service

router = APIRouter(prefix="/prompt-templates", tags=["prompt-templates"])

MAX_VARIABLES = 30


class PromptVariable(BaseModel):
    """变量声明：name 是内容里 {{name}} 引用的名字；required 且无 default 的变量渲染时必须传值。"""

    name: str = Field(min_length=1, max_length=64, pattern=VARIABLE_NAME_RE.pattern)
    description: str = ""
    required: bool = False
    default: str | None = None


class PromptDraft(BaseModel):
    """提示词内容与变量声明，保存与调试共用。变量最多 30 个且同名唯一，违反 422；内容引用未声明变量由服务层 400。"""

    content: str = Field(min_length=1)
    variables: list[PromptVariable] = Field(default_factory=list, max_length=MAX_VARIABLES)

    @field_validator("variables")
    @classmethod
    def _unique_names(cls, value: list[PromptVariable]) -> list[PromptVariable]:
        seen: set[str] = set()
        for v in value:
            if v.name in seen:
                raise ValueError(f"变量名重复：{v.name}")
            seen.add(v.name)
        return value


class PromptTemplateIn(PromptDraft):
    """创建 / 更新请求体（整体覆盖）。

    change_note 可选（≤500）：只在更新且真的升版本时写进新版本快照，没升版本时忽略；去首尾空白，空串当未传。
    """

    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    change_note: str | None = Field(None, max_length=500)

    @field_validator("change_note")
    @classmethod
    def _trim_change_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class PromptRenderIn(BaseModel):
    """渲染预览请求体：variables 为变量取值，未声明的键忽略。"""

    variables: dict[str, Any] = Field(default_factory=dict)


class PromptDebugIn(PromptDraft):
    """调试台一次试问（docs/15 RS-12）：content / variables 是编辑器当前内容（不必先保存），values 是变量取值；
    params 覆盖模型默认参数，留空的键继承；history 由前端保存并带上，上限与装配页调试相同。"""

    values: dict[str, str] = Field(default_factory=dict, max_length=MAX_VARIABLES)
    model_id: int
    params: ModelParams = Field(default_factory=ModelParams)
    message: str = Field(min_length=1, max_length=settings.CHAT_MESSAGE_MAX_CHARS)
    history: DebugHistory = Field(default_factory=list)


class TemplateBatchIn(BatchIn[Literal["delete"]]):
    """action 只接受 "delete"，其余值 422。"""


class SyncAgentsIn(BatchIn[Literal["sync"]]):
    """一键同步请求体：ids 1～100 个且去重；action 固定 sync，请求体可只传 ids。"""

    action: Literal["sync"] = "sync"


@router.get("")
def list_templates(
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    q: str | None = Query(None, max_length=64, description="名称模糊匹配"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """模板列表（分页，不含 content），支持名称模糊匹配；sort 可选 id / name / version / updated_at；附绑定智能体数。"""
    return prompt_template_service.list_templates(db, params, q, sort)


@router.post("")
def create_template(data: PromptTemplateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """新建模板；响应含 unused_variables（声明了但内容未使用）。409 重名；400 引用未声明变量。"""
    return prompt_template_service.create_template(db, data, user)


# 固定路径必须声明在 /{template_id} 之前
@router.post("/batch")
def batch_templates(data: TemplateBatchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """批量删除：逐条独立执行，仍被绑定的模板 409 进失败清单。"""
    return run_batch(db, data.unique_ids(), lambda template_id: prompt_template_service.delete_template(db, template_id, user))


@router.post("/debug")
def debug_prompt(data: PromptDebugIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """提示词调试台（docs/15 RS-12）：拿编辑器当前内容真的问一次指定模型，SSE 返回，事件形状同装配页调试。

    不落会话、不建运行记录，只进模型调用日志（用途「调试」）；比较多个模型由前端同时发多个请求。
    引用未声明变量、缺必填变量、模型不可用等都在建流之前以 400 返回。
    """
    turn = prompt_debug.prepare(db, content=data.content, variables=[v.model_dump() for v in data.variables], values=data.values,
                                model_id=data.model_id, params=data.params.to_dict(), message=data.message,
                                history=[h.model_dump() for h in data.history])
    return StreamingResponse(sse_stream(prompt_debug.stream(turn)), media_type="text/event-stream")


@router.post("/{template_id}/sync-agents")
def sync_template_agents(template_id: int, data: SyncAgentsIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """把模板当前版本一键同步到所选智能体草稿（docs/15 RS-13）：逐条独立执行，结果进成功 / 失败清单。

    只写草稿的 system_prompt 与 prompt_template_version，不发布、不动线上版本；已是最新的智能体成功且不改动。
    """
    template = prompt_template_service.get_template(db, template_id)
    # 每条同步都会提交，提交会让 template 过期、下一条再查一次库；先从会话里摘出来，渲染要用的列已加载，整批只查这一次
    db.expunge(template)
    return run_batch(db, data.unique_ids(), lambda agent_id: agent_service.sync_agent_template(db, agent_id, template, user))


@router.get("/{template_id}/agents")
def template_agents(template_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """绑定该模板的智能体清单（含是否落后于当前版本）。"""
    return prompt_template_service.get_template_agents(db, template_id)


@router.get("/{template_id}")
def get_template(template_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """模板详情（含 content）。"""
    return prompt_template_service.get_template_detail(db, template_id)


@router.put("/{template_id}")
def update_template(template_id: int, data: PromptTemplateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """整体覆盖更新；content / variables 变化时 version + 1 并写快照。"""
    return prompt_template_service.update_template(db, template_id, data, user)


@router.delete("/{template_id}")
def delete_template(template_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """删除模板（版本快照级联删除）。"""
    prompt_template_service.delete_template(db, template_id, user)
    return {"code": 0, "message": "ok"}


@router.get("/{template_id}/versions")
def list_versions(template_id: int, params: PageParams = Depends(page_params), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """版本历史（分页，版本倒序）。"""
    return prompt_template_service.list_versions(db, template_id, params)


@router.post("/{template_id}/rollback/{version_id}")
def rollback_template(template_id: int, version_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """回滚到指定版本：内容与变量恢复，version + 1；404 版本不属于该模板。"""
    return prompt_template_service.rollback_template(db, template_id, version_id, user)


@router.post("/{template_id}/render")
def render_template(template_id: int, data: PromptRenderIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """渲染预览：返回 {content, missing, unused}；缺必填变量 400。"""
    return prompt_template_service.render_template(db, template_id, data.variables)
