from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from app.db.base import Base


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="caller")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 令牌版本（M0，docs/15 OP-04）：JWT 里带 ver，重置密码 / 停用 / 改密 / 退出其他设备时 +1，旧令牌即失效
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 为真时除 /auth/me 与改密外全部 403「请先修改初始密码」（服务端强制）
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    display_name: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(32))
    password_changed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class ModelConfig(Base, TimestampMixin):
    __tablename__ = "models"
    __table_args__ = (
        CheckConstraint("fallback_model_id IS NULL OR fallback_model_id <> id", name="ck_models_fallback_not_self"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    api_base: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    default_params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # 能力标签（docs/15 RS-02）：取值只允许 vision（图片理解）/ tools（工具调用）/ reasoning（深度思考），去重保序
    capabilities: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    # 上下文窗口上限（token，1～2000000）；未配置为空，表示"未知 / 不展示"
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 备用模型（docs/15 RS-03，D-37）：智能体回答时本模型连不上 / 超时 / 限流 / 5xx / 熔断中，且还没吐字，就切到它重来一次。
    # 只用一层，不顺着备用的备用往下找；备用被停用时不切
    fallback_model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("models.id", ondelete="SET NULL"), nullable=True)
    price_input: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_output: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)


class Agent(Base, TimestampMixin):
    __tablename__ = "agents"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("models.id", ondelete="RESTRICT"), nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    kb_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    tool_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # 技能绑定（docs/17 §4.3）：与 kb_ids / tool_ids 同风格，JSONB 数组无外键，技能删除后残留 ID 装配时忽略。
    # 不塞进 tool_ids：技能不是"动作"，混进去会让工具列表与执行器都要多判一次类型
    skill_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    # 对话侧配置（docs/15 AG-06）：开场白 opening_statement 与开场问题 starter_questions，结构见 schemas.ChatConfig；
    # 只给界面展示，不写进消息表、不进模型上下文（D-24）
    chat_config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    # draft 从未发布 / published 线上可用 / offline 有线上版本但已下线（docs/15 3.2，FR-039）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 最近一次生成的版本号
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    # Prompt 模板绑定（FR-028）：保存时用模板 + 变量渲染进 system_prompt 并记下模板版本；运行时仍只读 system_prompt
    prompt_template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("prompt_templates.id", ondelete="SET NULL"), nullable=True)
    prompt_template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_variables: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # 发布语义（FR-039）：本行是草稿，对外入口只读 published_version 指向的不可变快照；从未发布为空
    published_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class AgentVersion(Base):
    """发布版本：不可变快照，字段只由 runtime.agent_config.snapshot_of 定义；回滚上线也生成新版本，历史不改写。"""

    __tablename__ = "agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_agent_versions_agent_version"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)  # 发布说明


class PromptTemplate(Base, TimestampMixin):
    """Prompt 模板（FR-028）：内容里用 {{name}} 引用 variables 声明的变量；content / variables 变化时 version + 1 并写快照。"""

    __tablename__ = "prompt_templates"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)


class PromptTemplateVersion(Base):
    """模板版本快照：与智能体的 agent_versions 同一套语义，回滚也产生新版本，历史不可篡改。"""

    __tablename__ = "prompt_template_versions"
    __table_args__ = (UniqueConstraint("template_id", "version", name="uq_prompt_template_versions_template_version"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # 本次升版本时的变更说明（docs/15 RS-13）；只改名称 / 描述不升版本，不写说明
    change_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class Skill(Base, TimestampMixin):
    """技能（docs/17 §4）：一套"怎么做事"的知识 + 可选附带资源，运行时按需加载。

    与提示词模板的分工：模板是"人设"（保存时渲染进 system_prompt，一变就升版本），
    技能是"操作手册"（只把 name + description 放进提示词，模型需要时调内置工具 load_skill 取正文）。
    always_on 为真的技能正文常驻注入系统提示，适合短小且每轮都要的规则。
    正文可能含内部地址与操作规则，与提示词模板同口径：接口不回传给分享访客、改动写审计。
    """

    __tablename__ = "skills"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 模型看到的名字，英文小写短横线（如 expense-form）：load_skill(name) 按它查找，重名会让模型取错手册
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # 给模型看的一句话，决定它会不会调用这个技能；非空是硬要求，空的描述等于技能永远不被加载
    description: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 附带资源清单 [{name, type, content}]，首版只存文本，不做文件上传
    resources: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    always_on: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")  # content / description 变化 +1
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)


class McpServer(Base, TimestampMixin):
    """外部 MCP 服务器（docs/17 §5，P5）。

    首版只接 HTTP / SSE 传输：stdio 等于在服务器上执行配置里写的任意命令
    （同类问题见 MaxKB CVE-2026-39417），且要在镜像里装运行时。

    凭据走 secret_enc，与 tools 同一套加密（core/security.encrypt_secret），
    任何接口都不回传明文，只回 has_secret。
    """

    __tablename__ = "mcp_servers"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    # http = Streamable HTTP（POST 一个端点，可返回 JSON 或 SSE 流）；sse = 旧版 HTTP+SSE（先 GET 拿端点）
    transport: Mapped[str] = mapped_column(String(16), nullable=False, default="http", server_default="http")
    url: Mapped[str] = mapped_column(String(512), nullable=False)
    # 非敏感请求头；含凭据的键在接口层 422 拒绝（与 tools.config.headers 同一判定）
    headers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    secret_enc: Mapped[str | None] = mapped_column(Text)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", index=True)
    # 出站白名单：只写主机名，执行时按域名后缀匹配（与 tools 的 allowed_hosts 同一套判定）。
    # 这里为空是拒绝 —— MCP 的地址由管理员配，没配白名单就无从判断目标是否可信。
    allowed_hosts: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    last_synced_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))


class Tool(Base):
    __tablename__ = "tools"
    # 工具名唯一（DB 约束，不是只靠服务层查重）：工作流 tool 节点按名字查工具，
    # 重名时那一查就无从判断该调哪一个。服务层的 _check_name_taken 只是给人一句好懂的 409，
    # 并发建同名工具时它是拦不住的 —— 唯一性必须由库兜底（rules/database.md）。
    __table_args__ = (
        UniqueConstraint("name", name="uq_tools_name"),
        # 按 MCP 服务统计与列出它同步下来的工具（mcp_service）；Alembic 接入前由历史脚本建，这里补声明免得模型与库漂移
        Index("ix_tools_mcp_server_id", "mcp_server_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    timeout: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 鉴权（M0，docs/15 RS-06）：auth 只放方式与位置 {type, location, name}，凭据加密后放 secret_enc，任何接口不回传
    auth: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    secret_enc: Mapped[str | None] = mapped_column(Text)
    # MCP 来源（docs/17 §5.2）：type='mcp' 时指向 mcp_servers，remote_name 是远端工具原名。
    # 不设外键到 mcp_servers：同步出来的行与服务器生命周期解耦，服务器删了这些行要留着
    # （否则会破坏已有智能体的 tool_ids 引用），由服务层在删除时统一停用。
    mcp_server_id: Mapped[int | None] = mapped_column(BigInteger)
    remote_name: Mapped[str | None] = mapped_column(String(128))
    # 分组（docs/15 RS-07）：导入接口文档时默认取文档标题，也能在工具表单里手填；空表示未分组
    group_name: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class EmbeddingModel(Base, TimestampMixin):
    """向量模型配置：知识库建库时绑一个，入库与检索都按它走（一个库一个模型，与 LLM 的 models 表并列）。

    为什么单独一张表而不是复用 models：models 是对话（chat/completions）配置，字段语义（价格、思考模式、
    默认参数）对 embedding 端点全都不适用；混在一起会让"模型"页面同时出现两种调用协议，选错就报 400。

    dim 必须是**受支持的维度之一**（app/rag/embedding_dims.SUPPORTED_DIMS）：切片表的向量按维度分了列
    （embedding_768 / _1024 / _1536 / _3072），没有对应列的维度插入直接报错。所以在保存时就校验，
    不留到入库时才炸 —— 入库在后台线程里，用户只看得到文档 failed（见 embedding_model_service.create/update）。

    api_key_enc 与 models.api_key_enc 同一口径：AES 加密落库，任何接口只回 has_key，明文不出服务端。
    """

    __tablename__ = "embedding_models"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    api_base: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # 该模型实际产出的向量维度：保存时校验它是受支持维度之一（决定写进哪一列），不满足拒绝
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    # 单次请求最多带几条文本（阿里云百炼 20，本地 oMLX 可更大）；入库流水线按它分批
    request_size: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class KnowledgeBase(Base, TimestampMixin):
    __tablename__ = "knowledge_bases"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 绑定的向量模型：建库时定，之后不可改（改了已有切片的向量就和库对不上）。
    # 2026-11-08 前是一个自由字符串 embedding_model，只记录不生效，默认值还写成了本平台不存在的
    # text-embedding-3-small；现在改成外键，入库与检索真的按它取模型。
    embedding_model_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False, index=True)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    # 权限：is_public=True 所有角色可见；False 仅 visible_roles 内角色可见
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    visible_roles: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kb_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="uploading", index=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 已入库切片数，处理中逐批递增
    chunk_total: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 分片后确定的计划切片总数；处理中据此算进度
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    processing_started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # 开始向量化入库的时间，据此算速度与剩余
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # ready / failed 的时间
    processing_node: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 负责处理的节点（主机名）：共享库上多个后端只续本机的文档
    heartbeat_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)  # 每批提交时刷新；长时间不动即中断，可续处理
    resume_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 本次处理从第几片接着做（续处理时非 0）
    # 文档启停（docs/15 KB-04）：停用的文档整篇不参与检索，但切片与进度都保留，随时可再启用。
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 分段规则快照（docs/15 KB-05）：process 接口按用户规则处理时写入，续处理 / 重新解析都读它，
    # 避免知识库参数被改后总数对不上而整篇重做。NULL = 老上传方式或改造前的文档，按知识库当前参数 + 默认规则处理。
    chunk_rules: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    # 每个可索引维度一个「只收非空行」的部分 HNSW 索引（余弦距离）。同一行只有一列有值，用部分索引更小更快；
    # 3072 维超过 pgvector 0.6 的 ANN 上限（2000），不建索引、检索走顺序扫描（见 app.rag.embedding_dims.is_indexed）。
    # 这里声明索引是为了让 create_all 建出的新库（CI、全新部署）与已跑过 migrations 的存量库结构一致；
    # 存量库/生产的索引由 scripts/migrations/20261115_120000_v3d1mx_embedding_per_dim_columns.py 建。
    __table_args__ = (
        Index("ix_document_chunks_embedding_768_hnsw", "embedding_768",
              postgresql_using="hnsw", postgresql_ops={"embedding_768": "vector_cosine_ops"},
              postgresql_where=text("embedding_768 IS NOT NULL")),
        Index("ix_document_chunks_embedding_1024_hnsw", "embedding_1024",
              postgresql_using="hnsw", postgresql_ops={"embedding_1024": "vector_cosine_ops"},
              postgresql_where=text("embedding_1024 IS NOT NULL")),
        Index("ix_document_chunks_embedding_1536_hnsw", "embedding_1536",
              postgresql_using="hnsw", postgresql_ops={"embedding_1536": "vector_cosine_ops"},
              postgresql_where=text("embedding_1536 IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    kb_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 向量按维度分列（2026-11-15）：pgvector 一列一个定长维度，同一实例里要支持不同维度的向量模型，
    # 只能一个维度一列。每行只有与所属知识库模型维度一致的那一列有值，其余为 NULL；检索按库的维度选列。
    # 没有 CHECK 约束兜底"只一列非空"：判据在检索侧（按维度选列 + IS NOT NULL），写入只有 pipeline 一处。
    # 维度集合与索引能力的唯一来源是 app.rag.embedding_dims，这里只用它的列名约定，不重复定义。
    embedding_768: Mapped[list | None] = mapped_column(Vector(768), nullable=True)
    embedding_1024: Mapped[list | None] = mapped_column(Vector(1024), nullable=True)
    embedding_1536: Mapped[list | None] = mapped_column(Vector(1536), nullable=True)
    # 3072 维超出 pgvector 0.6 的 ANN 索引上限（2000），这一列没有 HNSW，检索走顺序扫描；
    # 仍然支持它是因为 text-embedding-3-large 就是 3072 维，拒掉等于任务没做完。见 embedding_dims.is_indexed
    embedding_3072: Mapped[list | None] = mapped_column(Vector(3072), nullable=True)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    # 人工干预（docs/15 KB-04）：停用的切片两路召回都不返回；source 区分解析产物与人工新增，
    # 重新解析 / 续处理只重建 parsed，人工新增的（manual）保留（D-29）。
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="parsed")  # parsed / manual
    updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class Workflow(Base, TimestampMixin):
    __tablename__ = "workflows"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    graph: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # 草稿修订号：每保存一次 +1，与 published_version 无关（草稿改了线上不动）
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # draft 从未发布 / published 有线上版本（docs/15 FR-075，与智能体同一套语义）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    # 发布语义（FR-075）：本行是草稿，对外入口只读 published_version 指向的不可变快照；从未发布为空
    published_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class WorkflowVersion(Base):
    """工作流发布版本：不可变快照，字段只由 runtime.workflow_config.snapshot_of 定义；
    回滚上线也生成新版本，历史不改写（与 agent_versions 同一套语义）。"""

    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "version", name="uq_workflow_versions_workflow_version"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workflow_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)  # 发布说明


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    # 两个通道各自的会话列表（docs/15 3.7.1，M2a）：界面按 (本人, ui)，API Key 按 (Key, 终端用户)
    # kind 决定这个会话属于哪类对话，三种类型的归属列互斥（docs/17 §3.3）：唯一性交给 DB 约束，
    # 应用层漏判时会在写入处直接失败，而不是留下一行"既绑智能体又绑模型"的脏数据。
    __table_args__ = (
        Index("ix_conversations_user_channel_updated", "user_id", "channel", "updated_at"),
        Index("ix_conversations_api_key_end_user_updated", "api_key_id", "end_user", "updated_at"),
        Index("ix_conversations_share_end_user_updated", "share_id", "end_user", "updated_at"),
        Index("ix_conversations_user_kind_updated", "user_id", "kind", "updated_at"),
        CheckConstraint(
            "(kind = 'agent' AND agent_id IS NOT NULL AND workflow_id IS NULL AND model_id IS NULL)"
            " OR (kind = 'workflow' AND workflow_id IS NOT NULL AND agent_id IS NULL AND model_id IS NULL)"
            " OR (kind = 'model' AND model_id IS NOT NULL AND agent_id IS NULL AND workflow_id IS NULL)",
            name="ck_conversations_kind",
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 对话类型（docs/17 §3.1）：model 模型对话、agent 智能体对话、workflow 工作流对话。存量会话都是 agent
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="agent", server_default="agent")
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True)
    workflow_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True)
    # 模型对话直接指向模型行（不经过智能体）；与 agent_id / workflow_id 一样 CASCADE：删模型连带删会话，语义一致
    model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("models.id", ondelete="CASCADE"), nullable=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # 会话通道：ui = 登录界面里的会话；api = API Key 发起的会话，只对该 Key（与同一个 end_user）可见，界面里看不到；
    # share = 分享链接的访客会话（docs/15 3.6）。归属判定见 conversation_service.owns
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="ui", server_default="ui")
    api_key_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True)
    end_user: Mapped[str | None] = mapped_column(String(64), nullable=True)  # Key 背后的终端用户标识（调用方传），或分享公开模式的访客 id；不传为空
    share_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent_shares.id", ondelete="CASCADE"), nullable=True)  # channel=share 时的分享链接
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 标题来源（docs/15 CH-11、CH-20）：auto = 建会话时自动取首句；model = 首轮回答后由模型起的；user = 用户在对话页改过，之后不再自动改
    title_source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto", server_default="auto")
    # 置顶时间（docs/15 CH-11）：非空即置顶，列表按它倒序排在最前；取消置顶置空
    pinned_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # 对话摘要持久化（FR-031）：summary 覆盖 id ≤ summary_upto_message_id 的更早消息，按批增量折叠，不再每轮重算
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_upto_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    summary_updated_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class Message(Base):
    __tablename__ = "messages"
    # 调用方的幂等键在会话内唯一（只约束非空的）：超时重试同一条消息不会重复落库、重复调模型（docs/15 3.7.1，M2a）
    __table_args__ = (
        Index("uq_messages_conversation_client_message", "conversation_id", "client_message_id", unique=True,
              postgresql_where=text("client_message_id IS NOT NULL")),
        CheckConstraint("status IN ('complete', 'cancelled', 'failed')", name="ck_messages_status"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    client_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 这一轮对话的运行记录（用户消息与回答都记）：带 client_message_id 重试时据此回放首次的结果（docs/15 3.7.1）
    run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True, index=True)
    tool_calls: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    citations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    token_usage: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # 模型思维链（reasoning_content 全文，可空）：回答下方的"思考过程"折叠行，刷新后要能回看
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 失效时间（docs/15 CH-06、D-23 线性失效标记）：被"重新生成"替换掉的回答在这里记下时间，行本身保留。
    # 非空的消息不进模型上下文、不进 GET messages、不计消息数与预览；为空即有效（存量消息全部为空）
    superseded_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # 回答的结束状态（docs/15 CH-06）：complete 正常答完 / cancelled 被停止（正文是已生成的部分）/ failed 出错（正文是已生成的部分，
    # 可能为空）。用户消息恒为 complete。存量消息全是 complete（历史上被停止的回答分不出来）
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="complete", server_default="complete")
    # failed 时给使用者看的错误文案（chat_runner.public_error 脱敏后的，不含堆栈与内部地址）；内部原因只在 runs.error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 追问建议（docs/15 CH-16）：NULL = 还没生成过，[] = 生成过但没有合适的。存在这里，刷新与重复请求都不再调一次模型
    suggested_questions: Mapped[list | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False, index=True)


class ChatAttachment(Base):
    """对话附件（docs/15 CH-13，FR-063）：只存解析出的文本，不存原文件（D-26 选 A）。

    先上传后发送：上传时 conversation_id / message_id 为空，发送那条消息时一起写上（绑定后不可再用于别的消息）；
    一直没发送的由每日清理删掉。会话、消息、用户删除时随外键级联删除。
    """

    __tablename__ = "chat_attachments"
    __table_args__ = (
        Index("ix_chat_attachments_unbound", "user_id", "created_at", postgresql_where=text("message_id IS NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)  # content 的字数；列表只取它，不必把正文读出来
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")  # 文件太长，只读了前面一部分
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class MessageFeedback(Base, TimestampMixin):
    """助手回答的赞 / 踩（docs/15 CH-09）：一条消息最多一条反馈，由会话主人在对话页评价。

    message_id 唯一约束兜底"同一消息只有一条记录"（服务层 upsert，并发重复提交不新增行）；
    随消息 / 会话删除级联消失。reasons 用 JSONB 存原因代码，白名单在 feedback_service 校验。
    """

    __tablename__ = "message_feedbacks"
    __table_args__ = (
        UniqueConstraint("message_id", name="uq_message_feedbacks_message_id"),
        CheckConstraint("rating IN ('like', 'dislike')", name="ck_message_feedbacks_rating"),
        Index("ix_message_feedbacks_conversation_id", "conversation_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    rating: Mapped[str] = mapped_column(String(16), nullable=False)
    reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)


class Run(Base):
    __tablename__ = "runs"
    # 运营指标按来源排除调试流量、Key 用量按 api_key_id 聚合，都带发起时间区间
    __table_args__ = (
        Index("ix_runs_source_started_at", "source", "started_at"),
        Index("ix_runs_api_key_started_at", "api_key_id", "started_at"),
        Index("ix_runs_share_started_at", "share_id", "started_at"),  # 分享链接的每日总量按它计数（docs/15 3.6）
        # 工作台"卡住的运行""今日失败数"按 状态 + 时间窗 查；Alembic 接入前由历史脚本建，这里补声明免得模型与库漂移
        Index("ix_runs_status_started_at", "status", "started_at"),
        # 只含切换过的少数几行：删模型时外键置空要按它找引用
        Index("ix_runs_fallback_from_model_id", "fallback_from_model_id", postgresql_where=text("fallback_from_model_id IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True)
    workflow_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running", index=True)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    output: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_usage: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 用户感受到的首字耗时（从本轮开始处理到第一个正文分片，毫秒，docs/15 OP-07）。
    # 只在对话成功收尾时写入；失败 / 取消 / 工作流运行与存量记录保持 NULL，统计时排除。
    first_token_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # 运营统计快照（页面深度优化）：model_id 记发起时智能体绑定的模型（智能体换模型后旧运行仍归旧模型）；
    # cost 在收尾时按当时单价折算落库，改单价不追溯，趋势图不会被重写；conversation_id 让运行记录能跳回会话
    model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("models.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True)
    # 原本该用、但不可用的模型（docs/15 RS-03）：非空说明这次切到了备用模型，model_id 是实际回答的那个
    fallback_from_model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("models.id", ondelete="SET NULL"), nullable=True)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 触发来源（2026-09-25 从 input.source 提成列，docs/15 OP-09a）：chat / ui / api_key / schedule / debug。
    # 运营指标按它排除调试流量；server_default 让部署窗口里旧代码的写入不失败，迁移回填可重复执行纠正
    source: Mapped[str] = mapped_column(String(16), nullable=False, server_default="ui")
    agent_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 本次回答用的线上版本号；调试运行为空
    # 本次执行用的工作流线上版本号（FR-075）；试跑与 2026-11-15 之前的运行不记录（为空，不伪造版本号）
    workflow_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    api_key_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True)
    schedule_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("scheduled_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    share_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("agent_shares.id", ondelete="SET NULL"), nullable=True)  # source=share 时的分享链接
    # 执行它的进程，"主机名/进程号"（docs/15 OP-10）：重启后据此收尾自己留下的运行；2026-12-25 之前的记录为空
    node: Mapped[str | None] = mapped_column(String(128), nullable=True)


class ScheduledJob(Base):
    __tablename__ = "scheduled_jobs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    workflow_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    cron: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class ScheduleFire(Base):
    """定时任务的一次触发（docs/15 OP-12）：成功、失败、跳过、错过各留一条，任何一次没跑都能查。

    cron 触发的 fire_at 是"应触发时刻截到分钟"；manual（立即执行）是点击时刻。
    部分唯一索引 (schedule_id, fire_at) WHERE trigger = 'cron' 做跨进程去重：本地与服务器共用库时
    两个进程在同一分钟各触发一次，第二个插入会命中冲突、直接放弃本次执行（只有一行记录、只建一个运行）。
    manual 不在索引里：用户连点两次就应该真的跑两次。
    """

    __tablename__ = "schedule_fires"
    __table_args__ = (
        Index("ix_schedule_fires_schedule_id_fire_at", "schedule_id", text("fire_at DESC")),
        Index("uq_schedule_fires_cron_slot", "schedule_id", "fire_at", unique=True,
              postgresql_where=text("trigger = 'cron'")),
        # 保留期清理按 created_at 分批删：没有这个索引，每批 DELETE 的子查询都要全表扫
        Index("ix_schedule_fires_created_at", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    schedule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("scheduled_jobs.id", ondelete="CASCADE"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # cron 定时 / manual 立即执行
    fire_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # running / succeeded / failed / skipped / missed
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)  # 跳过与失败的中文原因
    run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("runs.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class AgentShare(Base):
    """智能体的分享体验链接（docs/15 3.6，PB-01）：一个智能体一条；访客打开 /s/{code} 免登录（public）或用平台账号（login）对话。
    限额一律显式范围，不用"0 表示不限"（避免 API Key 配额 0 的歧义）。"""

    __tablename__ = "agent_shares"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, unique=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)  # secrets.token_urlsafe 生成；重置链接时换新
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    access_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="public")  # public 免登录 / login 须平台账号（D-06）
    password_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)  # 访问密码（bcrypt），可空
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 改密码、改访问方式、重置链接时 +1，旧访客令牌失效
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=20)  # 整条链接每分钟（1～600）
    daily_message_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)  # 整条链接每天（1～100000），成本的硬上限
    visitor_daily_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=50)  # 每位访客每天（1～1000）
    allow_http_tools: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # 访客对话是否装配 HTTP 工具
    show_citations: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # 访客是否看得到引用（只给文档名与内容）
    # 公开访客的会话与运行记在创建者名下：创建者不能在分享还在时被删掉（RESTRICT）
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ShareQuotaUsage(Base):
    """分享链接的每日额度计数（2026-11-18）：一行 = 一条分享在一个自然日已消耗的对话次数。

    为什么单建计数表而不是继续 count(runs)：原来是"先 count 再放行"的 check-then-act，
    并发请求各自 count 到同一个未超限的数字后全部放行，链接每日总量这个**成本硬上限**直接失效。
    改成在数据库层做原子扣减（UPDATE ... WHERE used < quota 按影响行数判断，与 api_key_service.authenticate 同一范式），
    并发下由行锁串行化，不会超扣。

    为什么按天一行、而不是在 agent_shares 上放一个当日计数器：
    计数器要能自然过期（换天即归零），单列计数器还得额外写"跨天重置"的逻辑，而重置本身又是竞态点。
    按 (share_id, usage_date) 一行，换天就是换一行，INSERT ... ON CONFLICT 天然处理首次与并发。

    usage_date 存业务时区（REPORT_TIMEZONE）的自然日，与运营统计同一口径；
    存 UTC 的话，"今天"在时区边界上会和页面上看到的日期对不上。
    """

    __tablename__ = "share_quota_usage"
    __table_args__ = (UniqueConstraint("share_id", "usage_date", "visitor_id", name="uq_share_quota_usage_share_day_visitor"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    share_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent_shares.id", ondelete="CASCADE"), nullable=False, index=True)
    usage_date: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)  # 业务时区的自然日 00:00
    # 空串表示"整条链接的总量"，否则是某个访客的量。用空串而不是 NULL：
    # PostgreSQL 的唯一约束把 NULL 视为互不相等，用 NULL 会让"整条链接"这一行每次都能再插一条，唯一约束形同虚设。
    visitor_id: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ApiKey(Base):
    __tablename__ = "api_keys"
    # 清理 / 巡检按到期时间扫，只覆盖设了有效期的 Key（部分索引）；Alembic 接入前由历史脚本建，这里补声明免得模型与库漂移
    __table_args__ = (
        Index("ix_api_keys_expires_at", "expires_at", postgresql_where=text("expires_at IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)  # 鉴权按哈希查找
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 调用额度（docs/15 PB-11，2026-11-18 起可空）：NULL = 不限次数，0 = 一次都不能调。
    # 此前是 NOT NULL + 页面把 0 显示成"不限"，实际扣减条件 used < quota 恒不成立、每次都 429 —— 同一个值两种含义。
    # evaluates_none()：显式传 None 要落成 NULL（表示"不限"），而不是被列默认值 1000 顶掉
    quota: Mapped[int | None] = mapped_column(Integer().evaluates_none(), nullable=True, default=1000)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 入口治理（FR-025 / FR-026）：来源 IP 白名单（IP 或 CIDR 列表，空 = 不限制）；每分钟限速（0 = 用全局默认）
    allowed_ips: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 资源作用域（docs/15 3.7.1，D-09）：只能调这些智能体与工作流；检索时除公开库外只放行 kb_ids 内、且归属人可见的库。
    # 三者至少一个非空；没有"空 = 全部放行"的兜底
    agent_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    workflow_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    kb_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    last_used_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # 有效期（docs/15 PB-11，2026-11-18 起）：NULL = 永不过期；到期后 authenticate 直接 401「已过期」且不扣配额。
    # 判定一律在服务端（api_key_service.authenticate），前端只用于展示 is_expired。
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False, index=True)


class RunNode(Base):
    __tablename__ = "run_nodes"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    node_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # 运行当时的节点名称（docs/15 WF-08）：没起名字或早于这一列的日志为空，页面退回显示编号
    node_title: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    # 第几次尝试（docs/15 WF-10）：配了失败重试的节点每次尝试各留一条日志，从 1 开始；
    # 没有失败处理的节点恒为 1，与加这一列之前完全一致
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    input: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    output: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class SystemSetting(Base):
    """运行时可调参数（页面"导入设置"可改）：键值对，规格 / 范围 / 默认值在 services/settings_service.SPECS。

    只收调优型参数（导入并发、批大小），密钥与地址这类环境相关的仍走 .env。没存过的键用 .env 默认值。
    """
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 操作人用户名快照，审计明细另有完整记录


class LlmCall(Base):
    """一次模型调用的完整记录（2026-11-08）：请求报文、响应报文、地址、工具定义、耗时。

    **为什么要这张表**：原来的调用链（run_nodes 的 trace step）只记 content_chars 与
    工具名。排查"模型为什么这么回答""为什么没调工具""上游返回了什么"时全都看不到 ——
    而这些问题恰恰只能靠原始报文回答，猜是猜不出来的。

    **打码口径**：只有凭据打码（api_key 换成 ***），其余全部原样保存 ——
    地址、请求体、响应体、工具定义、思考过程、错误原文都要能看见。
    凭据不进日志是本项目的硬约束，其余内容对使用者完全透明。

    体积控制：单条请求 / 响应各截断到 config 里配置的上限（默认 256KB），
    超出部分注明原文长度。截断是"看得见的不完整"，不是"悄悄丢掉"。

    不设外键到 runs / models：运行记录会被清理，而调用日志是排查依据，要能独立留存；
    run_id / model_id 只作为可查询的普通列。
    """

    __tablename__ = "llm_calls"
    __table_args__ = (
        Index("ix_llm_calls_run_id_id", "run_id", "id"),
        Index("ix_llm_calls_started_at", "started_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 归属：run_id 为空表示不是对话发起的调用（如连通测试、摘要、检索改写）
    run_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    model_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    # 调用方：chat / workflow / debug / summary / rewrite / title（起会话标题）/ suggest（追问建议）/ probe / embedding
    purpose: Mapped[str] = mapped_column(String(24), nullable=False, default="chat", index=True)
    # 实际请求地址（完整 URL，含 base_url 与路径）——
    # 排查"配错 base_url""打到了哪个上游"全靠它
    url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    method: Mapped[str] = mapped_column(String(8), nullable=False, default="POST")
    # 请求报文（tool 定义、messages、参数全在里面）与响应报文（含 SSE 原文）
    request_body: Mapped[dict | None] = mapped_column(JSONB)
    response_body: Mapped[str | None] = mapped_column(Text)
    # 响应里解析出的正文与思考过程，便于不点开原文就能看
    response_text: Mapped[str | None] = mapped_column(Text)
    reasoning_text: Mapped[str | None] = mapped_column(Text)
    # 本次调用发出去的工具定义（名字 + 描述 + 参数声明），与使用的工具名分开：
    # 前者是"给了模型什么"，后者是"模型用了什么"
    tools_offered: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    tool_calls: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    http_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    # 用量与耗时
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 注意：**不要**再加 index=True —— 上面 __table_args__ 已经显式声明了
    # Index("ix_llm_calls_started_at")，两者叠加会让 create_all 生成两个同名索引，
    # 空库首次建表直接 DuplicateTable 崩掉（2026-11-08 CI 红了四次就是这条）。
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    # 报文是否被截断（超出上限）。true 时 request_body / response_body 里注明了原文长度
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class ToolCall(Base):
    """一次工具调用（docs/15 RS-09）：谁在什么时候调了哪个工具、传了什么、回了什么、花了多久。

    由 tools/call_log.py 写入，参数、结果、错误都打过码并各截到约 2000 字。
    tool_name 是调用当时的名字：工具可能改名或删除，记录要能独立看懂。不设外键，理由与 llm_calls 相同。
    run_id 为空表示不在一次运行里（工具页测试）。
    """

    __tablename__ = "tool_calls"
    # 三个索引都只在这里声明，列上不要再加 index=True（重名会让空库建表失败，见 LlmCall.started_at 的说明）
    __table_args__ = (
        Index("ix_tool_calls_tool_id_id", "tool_id", "id"),
        Index("ix_tool_calls_run_id_id", "run_id", "id"),
        Index("ix_tool_calls_started_at", "started_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tool_id: Mapped[int | None] = mapped_column(BigInteger)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # 取值见 tools/permission.py 的 SOURCES
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # success / failed / denied（被执行闸门拦下）
    arguments: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class AlertEvent(Base):
    """一条站内告警（docs/15 OP-11）：按「规则 + 对象」唯一，同一对象重复触发只累加次数、不刷屏。

    - `dedupe_key` 是事件对象的 id（模型 / 定时任务 / 文档 / API Key），与 `rule` 组成唯一键；
    - `occurrences` 是累计发生次数（静默期内 +1，超静默期只刷新内容与 last_at，不清零）；
    - `first_at / last_at` 是首次与最近一次触发时间，列表按 `last_at DESC` 排序；
    - `link` 是前端可直接跳转的站内路径（模型 / 定时任务 / 文档 / Key 的详情或列表抽屉）。
    已读状态按用户分开记在 alert_reads（告警本身没有归属人，所有 admin / developer 共用一张列表）。
    """

    __tablename__ = "alert_events"
    __table_args__ = (
        UniqueConstraint("rule", "dedupe_key", name="uq_alert_events_rule_dedupe"),
        # 列表与未读计数都按 last_at 倒序：排序与保留期清理（last_at < cutoff）共用这个索引
        Index("ix_alert_events_last_at", text("last_at DESC")),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # error / warning / info
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    link: Mapped[str | None] = mapped_column(String(255), nullable=True)
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    first_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    last_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class AlertRead(Base):
    """某个用户把某条告警标为已读（docs/15 OP-11）：主键 (alert_id, user_id)，重复标已读幂等。

    超静默期重新触发时服务端会删掉该告警的全部已读记录，使它重新变成未读；
    告警被保留期清掉时已读记录随外键级联删除。
    """

    __tablename__ = "alert_reads"
    alert_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("alert_events.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)


class AlertWebhook(Base, TimestampMixin):
    """群机器人 webhook（docs/15 OP-11，D-42 选 B）：告警除了站内铃铛，还推到飞书 / 钉钉 / 企业微信 / 通用群。

    为什么要加密 url
    ----------------
    钉钉机器人的 access_token、企业微信的 key 都在 URL 里 —— URL 本身就是凭据。
    所以 url_enc 与 secret_enc 一样用 Fernet 加密落库，任何接口只给 scheme://host/…末4位 的掩码，
    明文只在发送那一刻解密、用完即弃。

    字段语义
    --------
    - kind：feishu / dingtalk / wecom / generic，决定报文与签名方式；
    - min_severity：只推送级别 ≥ 它的告警（error > warning > info），避免全部群里收到 info；
    - last_sent_at / last_status / last_error：最近一次真实发送的结果，供管理端排查"群里为什么没收到"；
    - 全平台最多 10 条，由服务层在建前计数（不是库约束：上限是产品口径，不是数据完整性）。
    """

    __tablename__ = "alert_webhooks"
    # 名称唯一由库兜底（并发建同名时服务层的预查拦不住）
    __table_args__ = (UniqueConstraint("name", name="uq_alert_webhooks_name"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # feishu / dingtalk / wecom / generic
    url_enc: Mapped[str] = mapped_column(Text, nullable=False)
    secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_severity: Mapped[str] = mapped_column(String(16), nullable=False, default="warning", server_default="warning")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    last_sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # ok / failed / skipped
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 创建人只作留痕：删用户时置空，不连带删 webhook（群机器人是平台级配置，不属于某个人）
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
