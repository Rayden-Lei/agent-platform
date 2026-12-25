// 全站状态字典：中文文案 + 语义色（docs/07 第 6 节：published/success/ready 绿，draft/awaiting_review 橙，
// running/processing 蓝，failed 红）。筛选下拉与标签同源，页面里不许再各写一份映射。
export type StatusDomain =
  | 'run' | 'runType' | 'runSource' | 'agent' | 'workflow' | 'document' | 'enabled' | 'role'
  | 'toolType' | 'toolCall' | 'toolCallSource' | 'auditAction' | 'auditResource' | 'breaker' | 'nodeStatus' | 'provider' | 'visibility' | 'thinking'
  | 'chunkSource' | 'scheduleFire' | 'alertSeverity' | 'conversationChannel' | 'conversationKind'

export interface StatusMeta { label: string; color: string }

export const STATUS: Record<StatusDomain, Record<string, StatusMeta>> = {
  run: {
    running: { label: '运行中', color: 'processing' },
    success: { label: '成功', color: 'success' },
    failed: { label: '失败', color: 'error' },
    cancelled: { label: '已取消', color: 'default' },
    awaiting_review: { label: '待审核', color: 'warning' },
    // 派生状态：库里仍是 running，后端按阈值判成卡住（RunRow.stuck）；列表按它筛选走 ?stuck=true，不是 status=stuck
    stuck: { label: '卡住', color: 'error' },
  },
  runType: { chat: { label: '对话', color: 'blue' }, workflow: { label: '工作流', color: 'geekblue' } },
  runSource: {
    chat: { label: '对话', color: 'blue' },
    ui: { label: '界面运行', color: 'default' },
    api_key: { label: 'API Key', color: 'purple' },
    schedule: { label: '定时任务', color: 'cyan' },
    debug: { label: '调试', color: 'orange' }, // 装配页当场调试，运营指标默认不计
    share: { label: '分享访客', color: 'magenta' }, // 分享链接的访客对话（docs/15 3.6）
  },
  // 会话通道与对话类型（docs/04 4.6b 对话日志）：通道的颜色与 runSource 里对应的来源一致
  conversationChannel: { ui: { label: '界面', color: 'blue' }, api: { label: 'API Key', color: 'purple' }, share: { label: '分享访客', color: 'magenta' } },
  conversationKind: { agent: { label: '智能体', color: 'blue' }, model: { label: '模型', color: 'default' }, workflow: { label: '工作流', color: 'geekblue' } },
  agent: { draft: { label: '草稿', color: 'warning' }, published: { label: '已发布', color: 'success' }, offline: { label: '已下线', color: 'default' } },
  workflow: { draft: { label: '草稿', color: 'warning' }, published: { label: '已发布', color: 'success' } },
  document: {
    uploading: { label: '上传中', color: 'processing' },
    parsing: { label: '解析中', color: 'processing' },
    chunking: { label: '切片中', color: 'processing' },
    ready: { label: '就绪', color: 'success' },
    failed: { label: '失败', color: 'error' },
  },
  enabled: { true: { label: '启用', color: 'success' }, false: { label: '停用', color: 'default' } },
  // 切片来源（docs/15 KB-04）：解析产物会随重新解析重建，人工新增的在重建时保留（D-29）
  chunkSource: { parsed: { label: '解析', color: 'blue' }, manual: { label: '人工', color: 'purple' } },
  // 定时任务的触发记录（docs/15 OP-12）：成功 / 失败 / 跳过 / 错过都有颜色区分
  scheduleFire: {
    running: { label: '运行中', color: 'processing' },
    succeeded: { label: '成功', color: 'success' },
    failed: { label: '失败', color: 'error' },
    skipped: { label: '已跳过', color: 'default' },
    missed: { label: '错过', color: 'warning' },
  },
  // 站内告警级别（docs/15 OP-11）：error 红、warning 橙、info 蓝，与全站语义色一致
  alertSeverity: {
    error: { label: '错误', color: 'error' },
    warning: { label: '警告', color: 'warning' },
    info: { label: '提示', color: 'processing' },
  },
  role: { admin: { label: '管理员', color: 'red' }, developer: { label: '开发者', color: 'blue' }, caller: { label: '调用者', color: 'default' } },
  // MCP 工具（docs/17 §5）是从外部服务器同步来的，与内置、HTTP 并列成第三种来源
  toolType: { builtin: { label: '内置', color: 'blue' }, http: { label: 'HTTP', color: 'green' }, mcp: { label: 'MCP', color: 'purple' } },
  // 一次工具调用的结果（docs/15 RS-09）：拒绝是平台的执行闸门拦下的，不是工具本身坏了，所以与失败分开
  toolCall: { success: { label: '成功', color: 'success' }, failed: { label: '失败', color: 'error' }, denied: { label: '已拦截', color: 'warning' } },
  // 谁在调这个工具：与运行来源同名的取值沿用同一颜色，另外多出工作流节点与工具页测试两种
  toolCallSource: {
    chat: { label: '对话', color: 'blue' },
    api_key: { label: 'API Key', color: 'purple' },
    share: { label: '分享访客', color: 'magenta' },
    workflow: { label: '工作流', color: 'geekblue' },
    schedule: { label: '定时任务', color: 'cyan' },
    debug: { label: '调试', color: 'orange' },
    admin_test: { label: '工具页测试', color: 'default' },
  },
  auditAction: {
    login: { label: '登录', color: 'green' },
    login_failed: { label: '登录失败', color: 'red' },
    create: { label: '创建', color: 'blue' },
    update: { label: '更新', color: 'orange' },
    update_access: { label: '改访问权限', color: 'volcano' },
    delete: { label: '删除', color: 'red' },
    upload: { label: '上传', color: 'blue' },
    import: { label: '导入', color: 'blue' },
    reprocess: { label: '重新解析', color: 'orange' },
    // 按用户在导入向导里配的分段规则处理待处理文档（docs/15 KB-05）
    process: { label: '设置分段并处理', color: 'orange' },
    // 群机器人"测试发送"（docs/15 OP-11）
    test: { label: '测试', color: 'blue' },
    resume: { label: '续处理', color: 'orange' },
    publish: { label: '发布', color: 'orange' },
    restore: { label: '恢复到草稿', color: 'orange' },
    rollback: { label: '回滚', color: 'orange' },
    offline: { label: '下线', color: 'default' },
    enable: { label: '启用', color: 'green' },
    disable: { label: '停用', color: 'default' },
    reset_password: { label: '重置密码', color: 'volcano' },
    change_password: { label: '修改密码', color: 'volcano' },
    logout_others: { label: '退出其他设备', color: 'volcano' },
    rag_retrieve: { label: '知识检索', color: 'cyan' },
    api_key_ip_rejected: { label: 'Key 来源被拒', color: 'red' },
    // Key 生命周期（docs/15 PB-11）：过期 / 停用 / 归属账号停用被拒时留痕，轮换写 rotate
    api_key_expired: { label: 'Key 已过期被拒', color: 'red' },
    api_key_disabled: { label: 'Key 已停用被拒', color: 'red' },
    api_key_owner_inactive: { label: 'Key 归属账号不可用', color: 'volcano' },
    rotate: { label: '轮换密钥', color: 'volcano' },
    share_enable: { label: '开启分享', color: 'magenta' },
    share_update: { label: '修改分享', color: 'orange' },
    share_disable: { label: '关闭分享', color: 'default' },
    share_reset: { label: '重置分享链接', color: 'volcano' },
    // 运行记录页把卡住的运行（超过 STUCK_RUN_MINUTES 仍 running）标记为失败（docs/15 OP-10）
    mark_failed: { label: '标记失败', color: 'red' },
    // 运行记录页取消运行中的运行、用原入参重跑工作流（docs/15 OP-10）
    cancel: { label: '取消运行', color: 'default' },
    rerun: { label: '重跑', color: 'cyan' },
    // 人工审核节点提交结论（通过 / 驳回），detail 里有 decision 与 comment（docs/15 WF-11）
    review: { label: '审核', color: 'gold' },
    // 定时任务"立即执行"（docs/15 OP-05）：手动触发一次，停用的任务也能跑，必须留痕
    run_now: { label: '立即执行', color: 'cyan' },
    // 服务端导出（运行记录、知识库、审计日志）：导出的是可能含对话原文的批量数据，必须留痕
    export: { label: '导出', color: 'cyan' },
    // 下载文档原文件（docs/15 KB-04）
    download: { label: '下载', color: 'cyan' },
    // 在对话日志里查看他人会话的内容（docs/15 PB-09）
    view: { label: '查看', color: 'cyan' },
  },
  auditResource: {
    auth: { label: '登录', color: 'default' },
    conversation: { label: '会话', color: 'default' },
    model: { label: '模型', color: 'default' },
    agent: { label: '智能体', color: 'default' },
    prompt_template: { label: '提示词模板', color: 'default' },
    user: { label: '用户', color: 'default' },
    api_key: { label: 'API Key', color: 'default' },
    knowledge_base: { label: '知识库', color: 'default' },
    document: { label: '文档', color: 'default' },
    // 切片的人工增删改（docs/15 KB-04）
    document_chunk: { label: '切片', color: 'default' },
    workflow: { label: '工作流', color: 'default' },
    tool: { label: '工具', color: 'default' },
    skill: { label: '技能', color: 'default' },
    mcp_server: { label: 'MCP 连接器', color: 'default' },
    system_setting: { label: '系统参数', color: 'default' },
    agent_share: { label: '分享链接', color: 'default' },
    // 定时任务的增删改启停早就写审计（resource=schedule），字典里一直缺这一项，页面只能显示英文原文
    schedule: { label: '定时任务', color: 'default' },
    run: { label: '运行记录', color: 'default' },
    audit_log: { label: '审计日志', color: 'default' },
    // 告警推送的群机器人配置（docs/15 OP-11）
    alert_webhook: { label: '群机器人', color: 'default' },
  },
  breaker: { open: { label: '熔断中', color: 'error' }, half_open: { label: '熔断探测中', color: 'warning' }, closed: { label: '正常', color: 'success' } },
  nodeStatus: {
    pending: { label: '等待', color: 'default' },
    running: { label: '运行中', color: 'processing' },
    success: { label: '成功', color: 'success' },
    failed: { label: '失败', color: 'error' },
    // 节点失败但被 on_error=default / branch 接住，运行继续（docs/15 WF-10）
    exception: { label: '异常（已处理）', color: 'warning' },
    awaiting_review: { label: '待审核', color: 'warning' },
  },
  provider: {
    openai: { label: 'OpenAI 兼容', color: 'default' },
    deepseek: { label: 'DeepSeek', color: 'default' },
    qwen: { label: '通义千问', color: 'default' },
    moonshot: { label: '月之暗面', color: 'default' },
    zhipu: { label: '智谱', color: 'default' },
  },
  visibility: { true: { label: '公开', color: 'success' }, false: { label: '受限', color: 'warning' } },
  // 模型思考模式（default_params.thinking）：不设 = 跟随模型默认
  thinking: { disabled: { label: '关闭（更快）', color: 'success' }, enabled: { label: '开启', color: 'processing' } },
}

export const statusLabel = (domain: StatusDomain, value: string | boolean | null | undefined): string => {
  if (value === null || value === undefined) return '-'
  return STATUS[domain][String(value)]?.label ?? String(value)
}

// 筛选下拉的选项（与标签同源）
export const statusOptions = (domain: StatusDomain) => Object.entries(STATUS[domain]).map(([value, meta]) => ({ value, label: meta.label }))

export const roleLabel: Record<string, string> = Object.fromEntries(Object.entries(STATUS.role).map(([k, v]) => [k, v.label]))

// 节点类型的中文名（与工作流编辑器节点库一致）
export const NODE_TYPE_LABEL: Record<string, string> = {
  start: '开始', end: '结束', agent: '智能体', tool: '工具', condition: '条件', classifier: '问题分类', kb_retrieval: '知识库检索',
  code: '代码执行', http: 'HTTP 请求', loop: '循环', human_review: '人工审核', parallel: '并行', join: '汇聚',
}
