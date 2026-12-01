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

// --- 跨模块联动 API ---

export async function loadCrossDashboard(): Promise<any> {
  const response = await request('/api/cross/dashboard')
  if (!response.ok) throw new Error('跨模块看板读取失败')
  return await response.json()
}

export async function loadRouteObservations(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/observations`)
  if (!response.ok) throw new Error('路线关联观测加载失败')
  return await response.json()
}

export async function loadRouteIllegalClues(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/illegal-clues`)
  if (!response.ok) throw new Error('路线关联线索加载失败')
  return await response.json()
}

export async function loadReportSummary(reportId: number): Promise<any> {
  const response = await request(`/api/cross/report/${reportId}/summary`)
  if (!response.ok) throw new Error('报告汇总加载失败')
  return await response.json()
}

// --- 联合巡查合并审核 API ---

async function postJson(path: string, body: Record<string, unknown> = {}): Promise<any> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`接口返回 ${response.status}`)
  return await response.json()
}

export async function listJointSheets(): Promise<any> {
  const response = await request('/api/joint-review/sheets')
  if (!response.ok) throw new Error('合并审核单列表读取失败')
  return await response.json()
}

export async function getJointSheet(sheetId: number): Promise<any> {
  const response = await request(`/api/joint-review/sheets/${sheetId}`)
  if (!response.ok) throw new Error('合并审核单读取失败')
  return await response.json()
}

export async function createJointSheet(batchKey: string): Promise<any> {
  return postJson('/api/joint-review/sheets', { batch_key: batchKey })
}

export async function attachJointReport(sheetId: number, observationId: number): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/reports`, {
    observation_id: observationId,
  })
}

export async function adoptJointSighting(sheetId: number, sightingKey: string): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/adoptions`, {
    sighting_key: sightingKey,
  })
}

export async function verifyJointBox(
  sheetId: number,
  boxNo: string,
  collectionNo: string,
  operator: string,
): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/boxes/verify`, {
    box_no: boxNo,
    collection_no: collectionNo,
    operator,
  })
}

export async function handoverJointBox(
  requestId: number,
  sealCheck: string,
  operator: string,
  signedBy?: string,
): Promise<any> {
  return postJson(`/api/joint-review/requests/${requestId}/handover`, {
    seal_check: sealCheck,
    operator,
    signed_by: signedBy,
  })
}

export async function completeJointHandover(
  requestId: number,
  action: string,
  sealCheck: string,
  receiver: string,
  signedBy?: string,
): Promise<any> {
  return postJson(`/api/joint-review/requests/${requestId}/complete`, {
    action,
    seal_check: sealCheck,
    receiver,
    signed_by: signedBy,
  })
}

export async function reopenJointSheet(sheetId: number): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/reopen`)
}

export async function resubmitJointRequests(sheetId: number): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/requests/resubmit`)
}

export async function scheduleJointNext(sheetId: number, signedBy: string): Promise<any> {
  return postJson(`/api/joint-review/sheets/${sheetId}/schedule-next`, {
    signed_by: signedBy,
  })
}

export async function loadObservationReviewDetail(observationId: number): Promise<any> {
  const response = await request(`/api/joint-review/observations/${observationId}/review-detail`)
  if (!response.ok) throw new Error('审核详情读取失败')
  return await response.json()
}
