/** /api/fde 的请求封装：只做收发，判断逻辑留在 lib/fde.ts。 */

import { api } from '@/api/client'
import type {
  AcceptanceBoard,
  FdeProject,
  ProjectDetail,
  ProjectListResponse,
} from '@/lib/fde'

export function listProjects(params: {
  keyword?: string
  stage?: string
  page?: number
  pageSize?: number
}): Promise<ProjectListResponse> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 20),
  })
  if (params.keyword?.trim()) query.set('keyword', params.keyword.trim())
  if (params.stage) query.set('stage', params.stage)
  return api<ProjectListResponse>(`/fde/projects?${query.toString()}`)
}

export function getProject(id: string): Promise<ProjectDetail> {
  return api<ProjectDetail>(`/fde/projects/${id}`)
}

export function createProject(body: {
  code: string
  customer_name: string
  mode: string
  owner: string
  target_host: string
  note: string
}): Promise<{ project: FdeProject }> {
  return api<{ project: FdeProject }>('/fde/projects', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function issueToken(
  id: string,
  body: { name: string; scopes: string; expires_in_days: number },
): Promise<{ plaintext: string; first_command: string; notice: string }> {
  return api<{ plaintext: string; first_command: string; notice: string }>(
    `/fde/projects/${id}/tokens`,
    { method: 'POST', body: JSON.stringify(body) },
  )
}

export function revokeToken(id: string, tokenId: string, reason: string): Promise<unknown> {
  return api(`/fde/projects/${id}/tokens/${tokenId}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

export function advanceStage(
  id: string,
  body: { stage: string; evidence_kind: string; evidence_ref: string; summary: string },
): Promise<unknown> {
  return api(`/fde/projects/${id}/stage/advance`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function rollbackStage(id: string, body: { stage: string; reason: string }): Promise<unknown> {
  return api(`/fde/projects/${id}/stage/rollback`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function setChecklist(
  id: string,
  key: string,
  body: { status: string; evidence_ref: string; note: string },
): Promise<unknown> {
  return api(`/fde/projects/${id}/checklist/${key}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getAcceptance(): Promise<AcceptanceBoard> {
  return api<AcceptanceBoard>('/fde/acceptance')
}
