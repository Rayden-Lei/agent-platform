import { chatDebugStream, type AgentInput } from '../api'
import { useDebugChat } from './useDebugChat'

// 装配页调试（docs/15 3.4）：每轮把编辑器当前内容（含未保存修改）作为内联配置发出去
export function useAgentDebug(agentId: number, getConfig: () => AgentInput) {
  return useDebugChat((message, history, handlers, signal) => chatDebugStream(agentId, { message, history, config_source: 'inline', config: getConfig() }, handlers, signal))
}
