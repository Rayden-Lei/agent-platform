import type { ToolConfig, ToolParameters, ToolParamLocation, ToolPropertyType } from '../../api'

// HTTP 工具参数声明的编辑态与 config 的互转（FR-030、docs/15 RS-07）。
// 编辑态比 schema 多一种类型 json（数组 / 对象）：声明里只能写成文本，再把名字记进 config.degraded_params，
// 后端发送前按 JSON 还原。

export type ParamRowType = ToolPropertyType | 'json'

export interface ParamRow {
  key: number
  name: string
  type: ParamRowType
  /** 空表示按请求方法自动放：GET 放查询参数，其他放请求体 */
  location: ToolParamLocation | ''
  /** 对方接口里的名字，空表示与参数名相同 */
  remoteName: string
  required: boolean
  description: string
  enumText: string
}

export const PARAM_TYPE_LABEL: Record<ParamRowType, string> = {
  string: '字符串', number: '数值', integer: '整数', boolean: '布尔', json: '数组 / 对象',
}
export const LOCATION_LABEL: Record<ToolParamLocation, string> = {
  path: '路径', query: '查询参数', header: '请求头', body: '请求体字段', whole_body: '整个请求体',
}

let nextKey = 1

export const emptyRow = (): ParamRow => ({ key: nextKey++, name: '', type: 'string', location: '', remoteName: '', required: false, description: '', enumText: '' })

export function rowsFromConfig(config?: ToolConfig | null): ParamRow[] {
  const schema = config?.parameters
  if (!schema?.properties) return []
  const required = new Set(schema.required || [])
  const json = new Set(config?.degraded_params || [])
  return Object.entries(schema.properties).map(([name, prop]) => ({
    key: nextKey++,
    name,
    type: json.has(name) ? 'json' : prop.type,
    location: prop.location ?? '',
    remoteName: prop.remote_name ?? '',
    required: required.has(name),
    description: prop.description || '',
    enumText: (prop.enum || []).join(','),
  }))
}

/** 编辑态 → config 里的两项；没有数组 / 对象参数时不带 degraded_params */
export function configFromRows(rows: ParamRow[]): Pick<ToolConfig, 'parameters' | 'degraded_params'> {
  const properties: ToolParameters['properties'] = {}
  const required: string[] = []
  const json: string[] = []
  for (const row of rows) {
    const name = row.name.trim()
    if (!name) continue // 空行直接忽略，不当成错误
    const enumValues = row.type === 'string' ? row.enumText.split(',').map((s) => s.trim()).filter(Boolean) : []
    const remoteName = row.remoteName.trim()
    properties[name] = {
      type: row.type === 'json' ? 'string' : row.type,
      description: row.description.trim(),
      ...(enumValues.length ? { enum: enumValues } : {}),
      ...(row.location ? { location: row.location } : {}),
      ...(remoteName && remoteName !== name ? { remote_name: remoteName } : {}),
    }
    if (row.required) required.push(name)
    if (row.type === 'json') json.push(name)
  }
  return { parameters: { type: 'object', properties, required }, ...(json.length ? { degraded_params: json } : {}) }
}
