# 智枢 · 智能体平台

[![CI](https://github.com/Rayden-Lei/agent-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/Rayden-Lei/agent-platform/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.x-1C3C3C)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![License](https://img.shields.io/badge/License-MIT-yellow)

可私有化部署的大模型智能体中台。把模型接入、智能体配置与发布、流式对话、RAG 知识库、可视化工作流编排、运行监控与审计、API Key 与定时调度放在一个控制台里，让团队用一套底座搭建自己的 AI 应用。

![工作台](docs/screenshots/dashboard.png)

## 功能一览

| 模块 | 能力 |
|---|---|
| 模型接入 | 统一走 OpenAI 兼容协议，支持 DeepSeek、通义千问、月之暗面、智谱等厂商及自建推理服务；模型 API Key 加密入库，接口永不回传 |
| 智能体 | 提示词（手填或从提示词模板渲染）、模型、工具、知识库组合配置，版本发布与历史版本管理 |
| 提示词模板 | 变量声明与 `{{变量}}` 引用，内容变化自动升版本、可回滚，渲染预览；智能体绑定模板后改版不自动传播、列表标记"模板有新版本" |
| 对话 | SSE 流式输出，展示思考过程、工具调用与引用来源，支持中途中断，多轮记忆自动压缩为摘要 |
| 知识库 | 文档上传到 MinIO，按文件类型差异化分片，pgvector 向量检索与关键词检索混合召回，知识库级与切片级权限控制；十万行级表格可直接从页面导入：列表实时显示进度 / 速度 / 预计剩余，多篇排队，中断后从已入库的切片继续 |
| 工作流 | React Flow 画布拖拽编排，LangGraph 执行，12 类节点（含并行 / 汇聚），人工审核节点可暂停后续跑 |
| 工具 | 内置工具供智能体与工作流调用，HTTP 工具按参数声明（JSON Schema 子集）以结构化参数暴露给模型，可按统一契约扩展 |
| 运行记录 | 对话与工作流的每次运行留痕；模型、会话与成本在收尾时快照；按类型 / 状态 / 来源 / 智能体 / 工作流 / 模型 / 时间区间筛选，成功率、P50 / P95 与耗时分布随筛选联动；详情页看节点日志、输入输出与 Token |
| 管理 | 用户与角色（启停、重置密码）、审计日志（多条件筛选、展开明细、导出）、API Key（配额进度、来源白名单、限速）、定时任务（cron 校验、下次运行、立即触发、调度器状态）、系统参数（导入并发与批量、检索召回与重排阈值在页面上改、立刻生效） |
| 控制台 | 工作台的今日指标与环比、按状态趋势、待处理项、模型消耗；所有列表统一筛选同步 URL、服务端排序、行选择批量；智能体 / 工作流 / 知识库 / 运行记录有详情页承载运营统计与关联跳转，其余对象用抽屉并支持 `?open=` 深链 |

## 界面预览

<table>
  <tr>
    <td><img src="docs/screenshots/chat.png" alt="对话" /></td>
    <td><img src="docs/screenshots/workflow-editor.png" alt="工作流编辑器" /></td>
  </tr>
  <tr>
    <td align="center">流式对话：思考过程、工具调用与引用来源</td>
    <td align="center">可视化工作流：拖拽节点、连线编排</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/runs.png" alt="运行记录" /></td>
    <td><img src="docs/screenshots/models.png" alt="模型管理" /></td>
  </tr>
  <tr>
    <td align="center">运行记录：成功率、P50 / P95 与耗时分布</td>
    <td align="center">模型接入：OpenAI 兼容协议，多厂商与自建服务</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/agents.png" alt="智能体管理" /></td>
    <td><img src="docs/screenshots/audit-logs.png" alt="审计日志" /></td>
  </tr>
  <tr>
    <td align="center">智能体管理：草稿 / 发布与版本回滚</td>
    <td align="center">审计日志：多条件筛选与明细展开</td>
  </tr>
</table>

更多页面见 [docs/screenshots](docs/screenshots)。

## 架构

单体优先、内部模块化：一个 FastAPI 进程承载全部模块，靠目录与依赖方向划分边界，不拆微服务。

```
┌──────────────────────────────────────────────────────────────┐
│ 接入层   React 控制台（Vite 开发 / Nginx 静态）  REST API  SSE   │
├──────────────────────────────────────────────────────────────┤
│ 应用层   api/v1 路由 → services 业务                            │
│          认证 用户 模型 智能体 对话 会话 工具 知识库 工作流         │
│          运行记录 审计 API Key 定时任务                          │
├──────────────────────────────────────────────────────────────┤
│ 能力层   model_gateway 模型网关 │ rag 检索管道 │ workflow 引擎    │
│          tools 工具执行器 │ core 安全/鉴权/审计/调度器            │
├──────────────────────────────────────────────────────────────┤
│ 数据层   PostgreSQL + pgvector │ Redis（登录限流） │ MinIO（文档） │
└──────────────────────────────────────────────────────────────┘
```

依赖方向自上而下单向：路由只依赖服务，服务依赖能力层与数据层，能力层不反向依赖服务层。完整的核心链路（认证、对话、RAG、工作流、调度、运行记录生命周期、可观测性）与设计取舍见 [docs/02-架构设计.md](docs/02-架构设计.md)。

## 技术要点

- **工作流引擎**：把画布上的工作流 JSON 编译为 LangGraph 状态图执行，支持开始、结束、智能体、工具、条件分支、知识库检索、代码、HTTP、循环、人工审核、并行、汇聚 12 类节点；状态键带 reducer、节点只返回增量，并行分支在同一超步并发执行并由汇聚节点收集输出，图结构在保存与运行前校验；人工审核节点通过 `interrupt()` 暂停，管理端审批后用 `Command(resume=...)` 从断点续跑；节点之间用 `{{node_id.field}}` 引用上游输出。
- **RAG 检索**：向量检索与多关键词检索双路召回，RRF 融合后按词法覆盖率重排并做低分与断崖淘汰；对话前先把用户问题改写为多个子查询分别检索；召回前按切片权限快照硬过滤、重排后逐条鉴权，避免越权看到切片。
- **文档入库流水线**：向量化按并发数并行请求向量服务，与写库流水化（在飞批数 = 并发数 + 缓冲），但写库严格按批次顺序提交 —— 续处理靠"已入库切片数"定起点，乱序会算错缺口；每批提交刷新心跳，进程被杀后重启只续心跳已停的文档，心跳还在跳的说明另有进程在写，不抢。并发数、批大小、每次请求条数在页面「系统参数」可调，每篇文档开始处理时读一次。
- **流式对话**：SSE 事件契约固定为 `citations`、`delta`、`tool_call`、`tool_result`、`done`、`error` 六类；客户端中断后服务端在 `finally` 里把已生成内容落库并将运行记录置为 `cancelled`，不留永久 running；中间件用纯 ASGI 实现，避免 `BaseHTTPMiddleware` 破坏流式响应。
- **API Key 与配额**：API Key 与 JWT 共用 Bearer 头按前缀分流，库里只存哈希；配额扣减用带前置条件的 `UPDATE ... WHERE used < quota` 按影响行数判断，并发下不会超扣，用尽返回 429；管理类接口默认拒绝 API Key。
- **可观测性**：每个请求分配 `X-Request-Id`，贯穿日志、响应头与错误体；三类异常统一出口；`/system/status` 汇总向量后端、登录限流、数据库、调度器的降级状态，前端据此提示。
- **运营统计与列表契约**：`/stats/*` 在数据库侧按 `REPORT_TIMEZONE` 切天聚合，缺失日期补零；运行成本在收尾时按当时单价写入 `runs.cost`，改价不追溯；列表排序走白名单并带 `id` 副键，时间区间必须带时区且左闭右开，批量接口逐条执行、逐条返回成功与失败清单。
- **工程约束**：列表接口统一服务端分页且每页上限 100；前端用请求序号丢弃过期响应；数据库变更全部落幂等迁移脚本；文档与代码同批更新。

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.12、FastAPI、SQLAlchemy 2.0、Pydantic 2、LangGraph、LangChain、APScheduler |
| 数据 | PostgreSQL 16 + pgvector、Redis 7、MinIO |
| 前端 | React 19、TypeScript、Vite 5、Tailwind CSS v4、shadcn/ui、lucide-react、sonner、@ant-design/plots、React Flow、zustand、axios、dayjs |
| 部署 | Docker Compose 一键部署，或裸机 uvicorn + Nginx |
| 质量 | pytest、GitHub Actions CI、tsc 类型检查 |

## 快速开始

### 线上环境

线上部署在一台云服务器（Ubuntu 24.04，裸进程 + systemd，不用 Docker）。
push 到 main 后不用手动发布：服务器每 120 秒轮询一次，等这个提交的 CI 全绿才部署
（预检、健康检查，失败自动回滚），从 push 到上线约 5～6 分钟；CI 失败的提交不会上线。

> 具体的服务器地址、端口与部署细节属于内部运维信息，不随公开仓库提供。

### Docker Compose

```bash
cp .env.example .env        # 修改数据库密码、SECRET_KEY、AES_KEY 与向量模型配置
docker compose up -d --build
```

启动 api（8000）、web（18056）、postgres、redis、minio 五个容器，浏览器打开 `http://<主机>:18056`。默认管理员 `admin / admin123`，首次登录后请修改密码；登录页不显示默认账号，演示环境可用构建变量 `VITE_LOGIN_HINT` 加页脚提示。

> 线上那台**没有**用这套 compose，走的是 systemd 裸进程（内存只有 1.7 GB，
> 容器开销不划算）。compose 保留给本地或配置宽裕的机器。

### 本地开发

要求 Python 3.12+（uv 管理）、Node 20+，以及可用的 PostgreSQL（pgvector）、Redis、MinIO。

```bash
# 后端
cd backend
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env                                   # 按 docs/08 修改连接信息
PGPASSWORD=<密码> .venv/bin/python scripts/setup_db.py # 建库与 vector 扩展，只需一次
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 前端
cd frontend
npm install
npm run dev -- --port 18056 --host 0.0.0.0
```

Vite 会把 `^/api/` 代理到 `http://127.0.0.1:8000`（键必须是带尾斜杠的正则，否则前端路由 `/api-keys` 会被转给后端）。环境变量、迁移脚本与排障见 [docs/08-运行与部署.md](docs/08-运行与部署.md)。

### 测试

```bash
cd backend
.venv/bin/pytest                      # 全量（连接 .env 指向的库）
.venv/bin/pytest tests/test_kb.py -q  # 单文件
```

**跑全量请在数据库所在的那台机器上跑**：本机经 SSH 隧道连库时每次查询多付约 25ms（p50），
全量 1557 条要 27 分钟以上；在服务器上直连同一套库只要 4 分 20 秒。原因、做法与内存注意事项见
[docs/08 第 5 节](docs/08-运行与部署.md)。

CI 在每次 push 与 PR 时启动 pgvector 与 Redis 容器运行后端测试，并对前端做 `tsc --noEmit`、`npm run lint` 与 `vite build`。

## 目录结构

```
agent-platform/
├── backend/
│   ├── app/
│   │   ├── api/v1/          # 路由模块
│   │   ├── services/        # 业务逻辑
│   │   ├── model_gateway/   # OpenAI 兼容模型网关
│   │   ├── rag/             # 解析、分片、向量化、检索
│   │   ├── workflow/        # LangGraph 工作流引擎
│   │   ├── tools/           # 内置工具
│   │   ├── core/            # 鉴权、审计、请求上下文、调度器、分页
│   │   └── db/              # ORM 模型
│   ├── scripts/             # 建库、幂等迁移、联调脚本
│   ├── tests/               # pytest
│   └── .env.example
├── frontend/src/
│   ├── api/                 # 按领域拆分的接口函数与类型，index.ts 只 re-export
│   ├── pages/               # 一路由一页面，含四类核心对象的详情页
│   ├── components/          # common 通用件、layout 骨架、charts 图表、各领域子组件
│   ├── hooks/               # usePagedList / useAsyncData / useQueryState 等
│   ├── constants/           # 状态字典、资源注册表、导航
│   ├── utils/  store/       # 纯函数；登录态、系统状态轮询、未保存标记
├── docs/                    # 需求、架构、数据库、接口、规范、部署、路线
│   └── screenshots/         # 界面截图
├── docker-compose.yml
└── .env.example
```

## 文档

| 文档 | 内容 |
|---|---|
| [01-需求说明](docs/01-需求说明.md) | 功能需求、角色权限、实现状态、验收标准 |
| [02-架构设计](docs/02-架构设计.md) | 分层、代码结构、对话 / RAG / 工作流核心链路、设计决策 |
| [03-数据库设计](docs/03-数据库设计.md) | 表结构、外键语义、JSON 字段结构、迁移管理 |
| [04-接口设计](docs/04-接口设计.md) | 全部接口、响应结构、错误码、SSE 事件契约、分页与 API Key 契约 |
| [05-开发规范](docs/05-开发规范.md) · [06-后端规范](docs/06-后端规范.md) · [07-前端规范](docs/07-前端规范.md) | 开发纪律与写法约定 |
| [08-运行与部署](docs/08-运行与部署.md) | 本地开发、环境变量、迁移、两种部署、排障 |
| [09-演进路线](docs/09-演进路线.md) | 改进优先级与已知问题 |
| [10-差距分析](docs/10-差距分析.md) · [11-差距补齐PRD](docs/11-差距补齐PRD.md) · [12-差距补齐开发计划](docs/12-差距补齐开发计划.md) · [13-差距补齐评审报告](docs/13-差距补齐评审报告.md) | 面向企业级中台的差距盘点、补齐计划与评审 |
| [14-页面深度优化方案](docs/14-页面深度优化方案.md) | 页面从"表格 + 弹窗"改造为统计 / 详情 / 筛选批量的记录，含上线踩坑 |

完整索引见 [docs/README.md](docs/README.md)。

## 已知局限

当前定位是单团队使用的 MVP，尚未做多租户隔离。代码执行节点跑在子进程沙箱里：Linux 上有 bubblewrap 时做命名空间全隔离（含断网）；其他环境降级为"清空环境变量 + 资源限额 + 超时强杀"，挡不住读宿主文件，降级会在 `/system/status` 里报出来，此时仅限可信内部用户使用。出站请求（HTTP 工具、工作流 HTTP 节点）统一拦截内网与云元数据地址，并按白名单逐跳复核重定向。已知问题与改进优先级见 [docs/09-演进路线.md](docs/09-演进路线.md)，与企业级中台的差距盘点见 [docs/10-差距分析.md](docs/10-差距分析.md)。

## License

[MIT](LICENSE)
