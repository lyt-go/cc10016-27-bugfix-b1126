import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// 跨模块数据流 API
export async function buildMigrationFromLocations(trackIndividual: string): Promise<any> {
  const response = await request(`/api/cross/migration/from-locations?track_individual=${encodeURIComponent(trackIndividual)}`)
  if (!response.ok) throw new Error('迁徙路线生成失败')
  return await response.json()
}

export async function analyzeBehavior(speciesName: string): Promise<any> {
  const response = await request(`/api/cross/analysis/from-behavior?species_name=${encodeURIComponent(speciesName)}`)
  if (!response.ok) throw new Error('行为分析失败')
  return await response.json()
}

export async function triggerThreatFromPatrol(patrolId: number): Promise<any> {
  const response = await request(`/api/cross/threat/from-patrol/${patrolId}`, { method: 'POST' })
  if (!response.ok) throw new Error('威胁评估触发失败')
  return await response.json()
}

export async function updateSpeciesFromCensus(censusId: number): Promise<any> {
  const response = await request(`/api/cross/species/from-census/${censusId}`, { method: 'POST' })
  return await response.json()
}

export type CensusReview = {
  id: number
  类型: string
  receipt_no: string
  census_id: number
  species_name: string
  census_date: string
  adopted_scopes: Record<string, number>
  withdrawn_scopes: Record<string, number>
  conflict_with: string[]
  status: string
  reason: string
  note: string
}

export type PublicationEntry = {
  id: number
  receipt_no: string
  census_id: number
  species_name: string
  census_date: string
  count_result: number
  zero_confirmed: boolean
  adopted_scopes: Record<string, number>
  withdrawn_scopes: Record<string, number>
  result: string
  status: string
  conflict_with: string[]
  review_todo_id: number | null
}

/** 提交一份已确认普查的种群更新，返回种群更新回执（失败时返回后端拒绝原因）。 */
export async function submitCensusUpdate(censusId: number): Promise<{ ok: boolean; payload: any }> {
  const response = await request(`/api/cross/species/from-census/${censusId}`, { method: 'POST' })
  const payload = await response.json()
  return { ok: response.ok, payload }
}

/** 登记公布台账：每份普查回执实际采用的范围。 */
export async function loadPublicationLedger(): Promise<{ items: PublicationEntry[]; total: number }> {
  const response = await request('/api/cross/census/publication-ledger')
  if (!response.ok) throw new Error('登记公布台账读取失败')
  return await response.json()
}

/** 普查复核清单：冲突复核待办与补调查入口。 */
export async function loadCensusReviews(): Promise<{ items: CensusReview[]; total: number }> {
  const response = await request('/api/cross/census/reviews')
  if (!response.ok) throw new Error('普查复核清单读取失败')
  return await response.json()
}

/** 登记组把复核结果回写到普查待办。 */
export async function writebackCensusReview(
  todoId: number,
  reviewResult: string,
  note = '',
): Promise<{ ok: boolean; payload: any }> {
  const response = await request(`/api/cross/census/reviews/${todoId}/writeback`, {
    method: 'POST',
    body: JSON.stringify({ review_result: reviewResult, note }),
  })
  return { ok: response.ok, payload: await response.json() }
}

/** 给待核普查返回补调查入口。 */
export async function requestCensusResurvey(
  censusId: number,
  reason = '',
): Promise<{ ok: boolean; payload: any }> {
  const response = await request(`/api/cross/census/${censusId}/resurvey`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
  return { ok: response.ok, payload: await response.json() }
}

export async function linkRescueToSpecies(rescueId: number): Promise<any> {
  const response = await request(`/api/cross/species/from-rescue/${rescueId}`, { method: 'POST' })
  if (!response.ok) throw new Error('救护关联失败')
  return await response.json()
}

export async function checkDeviceLocations(deviceCode: string): Promise<any> {
  const response = await request(`/api/cross/locations/from-device?device_code=${encodeURIComponent(deviceCode)}`)
  if (!response.ok) throw new Error('设备信号检查失败')
  return await response.json()
}

export async function createResearchFromGenetic(sampleId: number): Promise<any> {
  const response = await request(`/api/cross/research/from-genetic/${sampleId}`, { method: 'POST' })
  if (!response.ok) throw new Error('研究成果生成失败')
  return await response.json()
}

export async function buildAnnualSummary(year: number): Promise<any> {
  const response = await request(`/api/cross/annual-summary?year=${year}`)
  if (!response.ok) throw new Error('年度总结生成失败')
  return await response.json()
}

export async function loadDataQuality(): Promise<any> {
  const response = await request('/api/cross/overview/data-quality')
  if (!response.ok) throw new Error('数据质量概览读取失败')
  return await response.json()
}
