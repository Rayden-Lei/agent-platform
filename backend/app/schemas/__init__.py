import re
from datetime import datetime
from typing import Annotated, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """分页响应信封，与 core.pagination.paginate 的返回结构一致。"""

    items: list[T]
    total: int
    page: int
    page_size: int


class LoginIn(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    role: str
    is_active: bool
    must_change_password: bool = False  # 为真时除 /auth/me 与改密外全部 403，前端据此弹改密框（docs/15 OP-04）
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


# API Key 调用方传的标识（docs/15 3.7.1）：end_user 是 Key 背后的终端用户、client_message_id 是消息幂等键。
# 只收这些字符：它们会进库、进日志、做等值比对，不能带空白与任意文本；违反 422
CALLER_ID_PATTERN = r"^[A-Za-z0-9._:@-]{1,64}$"


class MeOut(UserOut):
    """GET /auth/me：当前用户 + 对外地址 public_base_url（docs/15 PB-07：分享链接、API 调用示例用；空串表示前端用当前访问的地址）
    + 个人资料（docs/15 OP-03）：显示名、邮箱、手机号（脱敏，只露前 3 后 4 位）、最近改密与最近登录时间。"""
    public_base_url: str = ""
    display_name: Optional[str] = None
    email: Optional[str] = None
    phone_masked: Optional[str] = None
    password_changed_at: Optional[datetime] = None
    last_login_at: Optional[datetime] = None


EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
PHONE_PATTERN = r"^\+?[0-9][0-9-]{4,19}$"


class ProfileUpdateIn(BaseModel):
    """本人改资料（PUT /auth/me）：不带的字段不改，null 或空串清除。显示名 ≤64；邮箱 ≤128 且形如 a@b.c；
    手机号 5～20 位数字（可带 + 与 -）。违反 422。用户名与角色不能自己改。"""

    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = Field(None, max_length=64)
    email: Optional[str] = Field(None, max_length=128)
    phone: Optional[str] = Field(None, max_length=20)

    @field_validator("display_name", "email", "phone", mode="before")
    @classmethod
    def _blank_to_none(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not re.match(EMAIL_PATTERN, value):
            raise ValueError("邮箱格式不正确")
        return value

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not re.match(PHONE_PATTERN, value):
            raise ValueError("手机号只能是 5～20 位数字，可带 + 与 -")
        return value


class TokenOut(BaseModel):
    token: str
    user: UserOut


UserRole = Literal["admin", "developer", "caller"]
PASSWORD_MIN = 6
# 口令长度按 **UTF-8 字节** 计，不是字符数：bcrypt 5 对超过 72 字节的口令直接抛 ValueError，
# 而一个汉字占 3 字节 —— 按字符数限 128 的话，43 个汉字就超了，建用户 / 改密会 500（2026-11-14 审计）。
# 上限取 bcrypt 的硬边界，下限按字符数（6 个汉字 = 18 字节，是合理的最短口令）。
PASSWORD_MAX_BYTES = 72


def _check_password_bytes(value: str) -> str:
    """Pydantic 校验器：口令 UTF-8 字节数不超过 bcrypt 上限。

    放在请求模型层而不是服务层：这是**格式校验**（长度），按分层规范属于入口层；
    服务层的 core.security._password_bytes 是最后一道兜底（脚本直调服务时也拦得住），
    两层语义一致，但用户看到的 422 由这里给出。
    """
    if len(value.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise ValueError(f"口令过长（UTF-8 编码后 {len(value.encode('utf-8'))} 字节，上限 {PASSWORD_MAX_BYTES} 字节，一个汉字算 3 字节）")
    return value


class UserCreate(BaseModel):
    """新建用户（2026-10-05 起校验，422；此前空密码、role=superadmin 都能落库，超长用户名走 500）。
    用户名去掉首尾空白后 2～64 个字符且不含空白；密码至少 6 个字符，且 UTF-8 编码后不超过 72 字节。"""

    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=PASSWORD_MIN)
    role: UserRole = "caller"

    @field_validator("password")
    @classmethod
    def _password_within_bcrypt_limit(cls, value: str) -> str:
        return _check_password_bytes(value)

    @field_validator("username", mode="before")
    @classmethod
    def _clean_username(cls, value):
        value = value.strip() if isinstance(value, str) else value
        if isinstance(value, str) and any(ch.isspace() for ch in value):
            raise ValueError("用户名不能包含空白字符")
        return value


class UserUpdate(BaseModel):
    role: Optional[UserRole] = None
    is_active: Optional[bool] = None


class UserDeleteBlocker(BaseModel):
    """删除用户时的阻断项：kind 是清单里的标识，label 是中文名，count 是行数。"""

    kind: str
    label: str
    count: int


class UserDeleteImpact(BaseModel):
    """GET /users/{id}/delete-impact 的响应：能不能删、是不是自己、挡着的是什么。"""

    can_delete: bool
    is_self: bool
    blockers: list[UserDeleteBlocker] = Field(default_factory=list)


class UserRecentLogin(BaseModel):
    """一条登录记录：时间、来源 IP、成败。失败的尝试也记（只知道用户名时）。"""

    created_at: str
    ip: Optional[str] = None
    success: bool


class UserUsage30d(BaseModel):
    """近 30 天的运行用量：运行数、成功 / 失败、token 与成本。

    success_rate 没有可比较的样本时为 null（前端显示"-"），成本与 token 的类型 / 取整
    与 run_service.summarize_runs 一致。
    """

    total: int = 0
    success: int = 0
    failed: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    total_cost: float = 0.0
    success_rate: Optional[float] = None


class UserDetailOut(UserOut):
    """GET /users/{id} 的响应：列表项字段 + 最近登录 + 近 30 天用量 + 名下资源（docs/15 OP-13）。

    resources 只列 count>0 的项（为 0 的前端显示"暂无"）。
    """

    recent_logins: list[UserRecentLogin] = Field(default_factory=list)
    usage_30d: UserUsage30d = Field(default_factory=UserUsage30d)
    resources: list[UserDeleteBlocker] = Field(default_factory=list)


class ChangePasswordIn(BaseModel):
    """本人改密：旧密码错 400、新旧相同 400、新密码不满足长度 422。

    长度按 UTF-8 字节校验（bcrypt 硬上限 72 字节）；旧密码不设上限 ——
    它只需要能参与比对，超长时 verify_password 返回 False，按"旧密码不正确"处理。
    """

    old_password: str = Field(min_length=1)
    new_password: str = Field(min_length=PASSWORD_MIN)

    @field_validator("new_password")
    @classmethod
    def _new_password_within_bcrypt_limit(cls, value: str) -> str:
        return _check_password_bytes(value)


class ModelParams(BaseModel):
    """模型调用参数，模型的 default_params 与智能体的 params 共用这一个结构（FR-042）。

    只认这四个键，未知键 422 —— 2026-09-25 前两处都是裸 dict，智能体参数还从没生效过，写错键名也不会有任何提示。
    值为空表示不设置、继承上一层：运行时按"模型 default_params ← 智能体 params"合并（gateway.build_llm）。
    """

    model_config = ConfigDict(extra="forbid")
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    top_p: Optional[float] = Field(default=None, ge=0, le=1)
    max_tokens: Optional[int] = Field(default=None, ge=1, le=128000)
    thinking: Optional[str] = None  # disabled / enabled，以 extra_body 透传给 DeepSeek 类混合推理模型

    @field_validator("thinking")
    @classmethod
    def _check_thinking(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in ("disabled", "enabled"):
            raise ValueError("thinking 只能是 disabled 或 enabled")
        return value

    def to_dict(self) -> dict:
        """落库用：只存设置了的键，库里看得出哪些是显式配置、哪些在继承。"""
        return self.model_dump(exclude_none=True)


class ModelIn(BaseModel):
    name: str
    provider: str
    api_base: str
    api_key: str = ""  # 更新时留空表示沿用已有密钥；创建时非空（由 service 校验）
    model_name: str
    default_params: ModelParams = Field(default_factory=ModelParams)
    price_input: Optional[float] = Field(None, ge=0)
    price_output: Optional[float] = Field(None, ge=0)
    # 能力标签（docs/15 RS-02）：集合外的值 422；重复值去重保序后落库
    capabilities: list[Literal["vision", "tools", "reasoning"]] = Field(default_factory=list)
    context_window: Optional[int] = Field(None, ge=1, le=2000000)
    fallback_model_id: Optional[int] = None  # 备用模型（docs/15 RS-03）；空 = 不切换。存在性与"不能是自己"由服务层判（400）

    @field_validator("capabilities")
    @classmethod
    def _dedupe_capabilities(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class ModelDefaultsIn(BaseModel):
    """系统默认模型（PUT /models/defaults）：两个字段都必须出现，null 表示清除该项。"""

    model_config = ConfigDict(extra="forbid")
    default_chat_model_id: Optional[int]
    system_task_model_id: Optional[int]


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    provider: str
    api_base: str
    model_name: str
    default_params: dict
    capabilities: list[str] = Field(default_factory=list)
    context_window: Optional[int] = None
    fallback_model_id: Optional[int] = None
    fallback_model_name: Optional[str] = None
    is_enabled: bool
    price_input: Optional[float] = None
    price_output: Optional[float] = None
    # 列表附带的关联信息（页面深度优化）：引用该模型的智能体数、创建人、时间
    agents_count: int = 0
    created_by: Optional[int] = None
    created_by_username: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


STARTER_QUESTIONS_MAX = 6  # 首屏按钮位有限，再多就把输入框挤出屏幕（docs/15 1.2 冲突裁决）


class ChatConfig(BaseModel):
    """智能体的对话侧配置（agents.chat_config，docs/15 AG-06，FR-053）。只认这些键，未知键 422。

    开场白（Markdown）与开场问题只在新会话首屏展示：不写进消息表，也不进模型上下文（D-24）。
    首尾空白先去掉再量长度；开场问题去掉空的与重复的之后再数条数 —— 编辑时留着的空行不该占名额。
    allow_attachments：对话里能否上传文件（docs/15 CH-13），默认关；只对登录用户的对话生效。
    history_messages：每轮带给模型的历史条数（docs/15 AG-08），0 = 每个问题单独回答，空 = 跟随全局 CHAT_HISTORY_MAX_MESSAGES。
    max_tool_iterations：一轮回答里最多请求几轮工具，空 = 跟随全局 TOOL_CALL_MAX_ROUNDS。
    suggested_questions：回答之后要不要再给几个追问建议（docs/15 CH-16），默认关；每开一个智能体，每轮多一次模型调用。
    """

    model_config = ConfigDict(extra="forbid")
    opening_statement: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    starter_questions: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = Field(default_factory=list)
    allow_attachments: bool = False
    history_messages: Optional[int] = Field(None, ge=0, le=50)
    max_tool_iterations: Optional[int] = Field(None, ge=1, le=10)
    suggested_questions: bool = False

    @field_validator("starter_questions")
    @classmethod
    def _clean_questions(cls, value: list[str]) -> list[str]:
        cleaned = [q for q in dict.fromkeys(value) if q]
        if len(cleaned) > STARTER_QUESTIONS_MAX:
            raise ValueError(f"开场问题最多 {STARTER_QUESTIONS_MAX} 条")
        return cleaned


class AgentIn(BaseModel):
    """创建 / 更新智能体。system_prompt 与 prompt_template_id 二选一（FR-028）：
    绑定模板时 system_prompt 必须省略或为空，服务端用模板 + prompt_variables 渲染写入。"""

    name: str = Field(min_length=1, max_length=128)
    description: str = Field("", max_length=2000)
    system_prompt: str = Field("", max_length=20000)
    model_id: int
    params: ModelParams = Field(default_factory=ModelParams)  # 覆盖模型的 default_params，留空的键继承
    # 每个知识库对话时都要并行检索一次，不能无界；ID 必须是整数，重复的去掉
    kb_ids: list[int] = Field(default_factory=list, max_length=20)
    tool_ids: list[int] = Field(default_factory=list, max_length=20)
    # 技能（docs/17 §4）：与工具分开传，技能不是"动作"，混进 tool_ids 会让工具列表与执行器都要多判一次类型
    skill_ids: list[int] = Field(default_factory=list, max_length=20)
    prompt_template_id: Optional[int] = None
    prompt_variables: dict = Field(default_factory=dict)
    chat_config: ChatConfig = Field(default_factory=ChatConfig)  # 开场白与对话设置（FR-053、FR-055、FR-063）

    @field_validator("kb_ids", "tool_ids", "skill_ids")
    @classmethod
    def _dedupe_ids(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))


class AgentUpdateIn(AgentIn):
    """更新草稿：整体覆盖。expected_updated_at 是读到的 updated_at（乐观锁），与库中不一致 409，防止两个人同时改互相覆盖（docs/15 D-11）。"""

    expected_updated_at: datetime

    @field_validator("expected_updated_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("expected_updated_at 必须带时区，原样回传读取时拿到的 updated_at")
        return value


class PublishIn(BaseModel):
    note: Optional[str] = Field(None, max_length=200)  # 发布说明，进版本历史与审计


class AgentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: Optional[str]
    system_prompt: str
    model_id: int
    params: dict
    kb_ids: list
    tool_ids: list
    skill_ids: list = Field(default_factory=list)
    status: str
    version: int
    prompt_template_id: Optional[int] = None
    prompt_template_version: Optional[int] = None
    prompt_variables: dict = Field(default_factory=dict)
    chat_config: ChatConfig = Field(default_factory=ChatConfig)
    # 模板当前版本高于绑定时版本；模板改版不自动传播，由开发者重新保存
    prompt_template_outdated: bool = False
    # 列表附带的关联信息（页面深度优化）：模型名、模板名、创建人、时间、最近 7 天运行数与最近运行时间
    model_name: Optional[str] = None
    prompt_template_name: Optional[str] = None
    created_by: Optional[int] = None
    created_by_username: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    runs_7d: int = 0
    last_run_at: Optional[str] = None
    # 发布语义（FR-039）：本对象的配置字段是草稿；线上版本号与发布时间；草稿与线上快照是否不同（计算值，不入库）
    published_version: Optional[int] = None
    published_at: Optional[str] = None
    has_unpublished_changes: bool = False


class AgentPublishOut(AgentOut):
    """发布 / 回滚上线的结果：published 生成了新线上版本或重新上线；unchanged 与线上一致，什么都没做（幂等）。"""

    publish_result: str


class AgentDetailOut(AgentOut):
    """详情：在列表字段之上附关联对象（供详情页展示与跳转）与悬空引用清单。"""

    model: Optional[dict] = None
    tools: list = Field(default_factory=list)
    missing_tool_ids: list = Field(default_factory=list)
    knowledge_bases: list = Field(default_factory=list)
    missing_kb_ids: list = Field(default_factory=list)
    skills: list = Field(default_factory=list)
    missing_skill_ids: list = Field(default_factory=list)
    prompt_template: Optional[dict] = None
    # 草稿与线上两份同形快照（字段由 runtime.agent_config.snapshot_of 定义）；从未发布时 live_snapshot 为空
    draft_snapshot: dict = Field(default_factory=dict)
    live_snapshot: Optional[dict] = None


class AgentBriefOut(BaseModel):
    """可对话智能体的对外资料（GET /agents/available）。caller 与 API Key 都拿得到，
    字段白名单靠这个模型保证：提示词、模型、工具、知识库、模板变量一律不出。
    名称、描述、开场白与开场问题取线上快照；时间是发布时间 —— 不能用 updated_at，那是草稿的编辑时间（2026-09-25 一次切换）。"""

    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: Optional[str] = None
    opening_statement: Optional[str] = None  # Markdown；没配置为空
    starter_questions: list[str] = Field(default_factory=list)
    allow_attachments: bool = False  # 登录用户的对话能否上传文件；API Key 与分享访客始终不能（docs/15 CH-13）
    suggested_questions: bool = False  # 回答结束后能否再要几个追问建议（docs/15 CH-16）
    published_at: Optional[datetime] = None
