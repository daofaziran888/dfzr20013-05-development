/** 撤场交接（撤场车单 / 箱号台账 / 交接签收）接口封装。 */
import { fetchJson, request } from './client'

export type Stage = 'pending' | 'loaded' | 'departed' | 'signed'

export interface ReserveInfo {
  for_deco?: string
  reason?: string
  at?: string
  by?: string
}

export interface BoardItem {
  box_no: string
  material?: string
  spec?: string
  qty: number
  accept_qty: number
  stage: Stage
  stage_label: string
  state: string
  reserve: ReserveInfo | null
  written_off: boolean
  deco_code?: string
}

export interface BoxDto {
  box_no: string
  material?: string
  spec?: string
  deco_code?: string
  deco_name?: string
  rent_party?: string
  list_qty: number
  accept_qty: number
  accept_pieces?: number
  accept_result: string
  state: string
  state_label: string
  vehicle_code?: string | null
  reserve: ReserveInfo | null
  written_off: boolean
  writeoff_code?: string | null
  registered_at?: string
  departed_at?: string | null
  returned_at?: string | null
}

export interface Decision {
  box_no: string
  material?: string
  qty: number
  accept_qty: number
  accept_pieces?: number
  deco_code?: string
  deco_name?: string
  deco_confirmed: boolean | null
  stage: Stage
  reserve: ReserveInfo | null
  releaseable: boolean
  reasons: string[]
}

export interface Handover {
  code: string
  vehicle_code: string
  status: string
  requester: string
  note?: string
  created_at?: string
  accepted_at?: string | null
  acceptor?: string | null
  decisions: Decision[]
  releaseable_box_nos: string[]
  blocked_box_nos: string[]
}

export interface Signoff {
  code: string
  vehicle_code: string
  signer: string
  signed_at: string
  actual_box_nos: string[]
  actual_count: number
  newly_written_off: string[]
  already_signed: string[]
  writeoff_count: number
}

export interface CorrectionRecord {
  box_no: string
  action: string
  reserve_for?: string | null
  reason: string
  actor: string
  at: string
}

export interface VehicleDto {
  code: string
  seq: number
  status: string
  driver: string
  plate: string
  vehicle_type?: string
  issued_by: string
  issued_at?: string
  remark?: string
  return_ref?: string
  deco_code?: string
  corrections: CorrectionRecord[]
  handover_codes: string[]
  latest_handover: Handover | null
  signoff: Signoff | null
  handover_code?: string | null
  departed_at?: string | null
  signoff_code?: string | null
  counts: {
    total: number
    pending: number
    loaded: number
    departed: number
    signed: number
    waiting_load: number
    on_truck: number
    signed_count: number
  }
  items: BoardItem[]
}

export interface MaterialBucket {
  boxes: number
  accept_qty: number
  on_site: number
  loaded: number
  departed: number
  returned: number
  reserved: number
  written_off: number
}

export interface InventorySummary {
  total_boxes: number
  total_accept_qty: number
  not_loaded_accept_qty: number
  loaded_accept_qty: number
  departed_accept_qty: number
  returned_accept_qty: number
  reserved_accept_qty: number
  written_off_accept_qty: number
  stock_on_hand_accept_qty: number
  by_material: Record<string, MaterialBucket>
}

export interface EventDto {
  id: number
  event_id: string
  at: string
  type: string
  vehicle_code?: string | null
  actor?: string
  detail: string
  box_nos: string[]
}

export interface Board {
  ok: boolean
  generated_at: string
  context: {
    return_ref?: string
    return_title?: string
    deco_code?: string
    deco_name?: string
    deco_owner?: string
    rent_party?: string
    rent_signer?: string
    withdraw_owner?: string
  }
  summary: InventorySummary
  vehicles: VehicleDto[]
  boxes: BoxDto[]
  events: EventDto[]
}

export interface ActionResponse {
  ok: boolean
  message: string
  replayed?: boolean
  [key: string]: unknown
}

const BASE = '/api/withdrawal'

export function getBoard(): Promise<Board> {
  return fetchJson<Board>(`${BASE}/board`)
}

export async function postWithdrawal(path: string, body: Record<string, unknown> = {}): Promise<ActionResponse> {
  const response = await request(`${BASE}${path}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  const data = (await response.json().catch(() => ({}))) as ActionResponse & { detail?: string }
  if (!response.ok) {
    throw new Error(data.detail || `接口返回 ${response.status}，操作未完成`)
  }
  return data
}

export function newSubmitId(prefix: string): string {
  return `ui-${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
}
