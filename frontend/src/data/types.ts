/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  judgment?: RetestJudgment
}

export type RetestItem = {
  指标: string
  原样本值?: string | number | null
  补正值?: string | number | null
  实际使用值?: string | number | null
  本项下限: number
  达标: boolean
  缺项: boolean
  待补原因?: string
  不达标原因?: string
}

export type RetestJudgment = {
  验收报告?: number | null
  修复项目?: number | null
  项目名称?: string
  项目下限: Record<string, number>
  单项判定: RetestItem[]
  生态评分?: number | null
  综合判定: string
  可签发: boolean
  passed?: boolean
  待补原因: string[]
  未达标原因?: string[]
  样本修订?: number | null
  样本已更正?: boolean
  原样本值?: Record<string, unknown>
  补正值?: Record<string, unknown>
  实际使用值?: Record<string, unknown>
  实验室回执?: {
    接收角色: string
    接收人: string
    实验室回执编号: string
    说明: string
  }
  签发快照?: boolean
  签发时间?: string
  签发时修订?: number | null
  当前样本修订?: number | null
  是否已签发?: boolean
  是否可完工?: boolean
  待办?: { 类型: string; 原因: string; 状态: string; 来源: string }[]
  回查说明?: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
