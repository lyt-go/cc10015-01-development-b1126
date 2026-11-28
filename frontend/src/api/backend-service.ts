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

export async function fetchSnapshot(key: string): Promise<Record<string, any>> {
  const response = await request(`/api/snapshot/${key}`)
  if (!response.ok) throw new Error('跨模块快照读取失败')
  return await response.json()
}

// ---------------------------------------------------------------------------
// 布设工作流：候选单预览/建单/更正、改线范围变更、续班与设备领用
// ---------------------------------------------------------------------------

export type CandidatePreview = {
  航次编号: string
  included: Array<Record<string, any>>
  excluded: Array<Record<string, any>>
  included_count: number
  excluded_count: number
}

export async function previewCandidates(cruiseNo: string): Promise<CandidatePreview> {
  const response = await request(`/api/workflow/station-candidates/preview?cruise_no=${encodeURIComponent(cruiseNo)}`)
  if (!response.ok) throw new Error('候选单预览读取失败')
  return await response.json()
}

export async function createCandidate(payload: {
  cruise_no: string
  team: string
  leader: string
  station_ids?: number[]
}): Promise<ActionResult> {
  const response = await request('/api/workflow/station-candidates', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function removeCandidateStation(
  sheetId: number,
  stationId: number,
  reason: string,
): Promise<ActionResult> {
  const response = await request(`/api/workflow/station-candidates/${sheetId}/remove-station`, {
    method: 'POST',
    body: JSON.stringify({ station_id: stationId, reason }),
  })
  return await response.json()
}

export async function fetchHandoff(cruiseNo: string, team: string): Promise<Record<string, any>> {
  const query = new URLSearchParams({ cruise_no: cruiseNo, team }).toString()
  const response = await request(`/api/workflow/station-candidates/handoff?${query}`)
  if (!response.ok) throw new Error('续班信息读取失败')
  return await response.json()
}

export async function fetchReceipts(cruiseNo: string): Promise<PageResult> {
  const response = await request(`/api/workflow/station-candidates/receipts?cruise_no=${encodeURIComponent(cruiseNo)}`)
  if (!response.ok) throw new Error('派发回执读取失败')
  return await response.json()
}

export async function applyScopeChange(payload: {
  cruise_no: string
  reason: string
  effective_candidate_id: number
  approver?: string
  changes: Array<{ station_id: number; 经纬度坐标: string }>
}): Promise<ActionResult> {
  const response = await request('/api/workflow/scope-change', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function createRequisition(payload: {
  assignment_id: number
  cruise_no: string
  team: string
  receiver: string
}): Promise<ActionResult> {
  const response = await request('/api/workflow/equipment-requisitions', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function listRequisitions(cruiseNo?: string): Promise<PageResult> {
  const query = cruiseNo ? `?cruise_no=${encodeURIComponent(cruiseNo)}` : ''
  const response = await request(`/api/workflow/equipment-requisitions${query}`)
  if (!response.ok) throw new Error('领用依据读取失败')
  return await response.json()
}
