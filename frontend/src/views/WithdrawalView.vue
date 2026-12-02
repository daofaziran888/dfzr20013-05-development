<template>
  <section class="page withdrawal-page" data-testid="withdrawal-page">
    <header class="page-head">
      <div>
        <h2>撤场交接</h2>
        <p class="page-desc">
          撤场负责人按实际出库批次发布归还装车单（撤场车单）；布置工程凭搭建验收与物料箱号逐箱校验放行；
          车单看板按车次排列，跟踪每箱「待装 → 已装上 → 已出门 → 租方已签收」，租方签收实际交还数后仓库才按箱号销账。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="btn-refresh-board" type="button" :disabled="loading" @click="reload">
          {{ loading ? '刷新中…' : '刷新看板' }}
        </button>
        <button class="btn" data-testid="btn-reset-demo" type="button" :disabled="busyGlobal" @click="resetDemo">
          重置标准试演场景
        </button>
        <button class="btn primary" data-testid="btn-new-vehicle" type="button" @click="openCreate">
          新建归还装车单
        </button>
      </div>
    </header>

    <div v-if="board" class="context-strip" data-testid="context-strip">
      <span><b>归还事项</b>{{ board.context.return_ref }} · {{ board.context.return_title }}</span>
      <span><b>布置清单</b>{{ board.context.deco_code }} {{ board.context.deco_name }}（负责人 {{ board.context.deco_owner }}）</span>
      <span><b>租方</b>{{ board.context.rent_party }}（签收人 {{ board.context.rent_signer }}）</span>
      <span><b>撤场负责人</b>{{ board.context.withdraw_owner }}</span>
    </div>

    <div class="stat-row withdrawal-stats">
      <article class="stat-card" data-testid="stat-not-loaded">
        <span class="stat-label">未装 · 待装验收数量</span>
        <strong class="stat-value tone-pending">{{ board?.summary.not_loaded_accept_qty ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-loaded">
        <span class="stat-label">已装 · 装车验收数量</span>
        <strong class="stat-value tone-loaded">{{ board?.summary.loaded_accept_qty ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-departed">
        <span class="stat-label">已出门 · 在途数量</span>
        <strong class="stat-value tone-departed">{{ board?.summary.departed_accept_qty ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-returned">
        <span class="stat-label">实际交还 · 签收销账</span>
        <strong class="stat-value tone-signed">{{ board?.summary.returned_accept_qty ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-reserved">
        <span class="stat-label">下一场预留 · 留场</span>
        <strong class="stat-value tone-reserve">{{ board?.summary.reserved_accept_qty ?? 0 }}</strong>
      </article>
      <article class="stat-card" data-testid="stat-stock">
        <span class="stat-label">仓库未销账库存</span>
        <strong class="stat-value">{{ board?.summary.stock_on_hand_accept_qty ?? 0 }}</strong>
      </article>
    </div>

    <p v-if="message" class="action-message" :class="message.kind" role="status" data-testid="action-message">
      <span>{{ message.text }}</span>
      <em v-if="message.replayed" class="replay-tag">幂等补传 · 原回执</em>
      <button class="link" type="button" @click="message = null">关闭</button>
    </p>
    <p v-else-if="loadError" class="error-text" role="alert">{{ loadError }}</p>

    <h3 class="section-title">车单看板（按先后车次排列）</h3>
    <div class="board-scroll" data-testid="vehicle-board">
      <article
        v-for="v in board?.vehicles ?? []"
        :key="v.code"
        class="vehicle-card"
        :data-testid="`vehicle-card-${v.code}`"
        :data-status="v.status"
      >
        <header class="vehicle-head">
          <div class="vehicle-title">
            <span class="seq-badge">第 {{ v.seq }} 车</span>
            <span class="vehicle-code" data-testid="vehicle-code">{{ v.code }}</span>
            <span class="status-badge" :class="statusTone(v.status)">{{ v.status }}</span>
          </div>
          <div class="vehicle-meta">
            <span>司机：{{ v.driver }}</span>
            <span v-if="v.plate">车牌：{{ v.plate }}</span>
            <span v-if="v.vehicle_type">{{ v.vehicle_type }}</span>
            <span>发布：{{ v.issued_by }} · {{ v.issued_at }}</span>
          </div>
          <p v-if="v.remark" class="vehicle-remark">{{ v.remark }}</p>
        </header>

        <div class="count-chips" data-testid="vehicle-counts">
          <span class="chip chip-pending">待装 {{ v.counts.pending }}</span>
          <span class="chip chip-loaded">已装上 {{ v.counts.loaded }}</span>
          <span class="chip chip-departed">已出门 {{ v.counts.departed }}</span>
          <span class="chip chip-signed">租方已签收 {{ v.counts.signed }}</span>
        </div>

        <ul class="box-list">
          <li v-for="item in v.items" :key="item.box_no" class="box-row" :data-stage="item.stage">
            <label class="box-check">
              <input
                type="checkbox"
                :checked="isChecked(v.code, item.box_no)"
                :disabled="item.stage !== 'pending'"
                :data-testid="`check-${v.code}-${item.box_no}`"
                @change="toggleCheck(v.code, item.box_no)"
              />
            </label>
            <span class="box-no" :data-testid="`box-no-${item.box_no}`">{{ item.box_no }}</span>
            <span class="box-mat">{{ item.material }}<template v-if="item.spec"> · {{ item.spec }}</template></span>
            <span class="stage-badge" :class="`stage-${item.stage}`">{{ item.stage_label }}</span>
            <span v-if="item.reserve" class="reserve-tag" :title="item.reserve.reason">
              预留：{{ item.reserve.for_deco || '下一场' }}
            </span>
            <span v-if="item.written_off" class="writeoff-tag">已销账</span>
          </li>
          <li v-if="!v.items.length" class="box-empty">本车清单已更正清空（箱件已全部退回现场）</li>
        </ul>

        <div v-if="v.corrections.length" class="correction-log" data-testid="correction-log">
          <p v-for="(c, idx) in v.corrections" :key="idx" class="correction-line">
            更正：{{ c.box_no }}（{{ correctionActionLabel(c.action) }}）— {{ c.reason }} · {{ c.actor }} {{ c.at }}
          </p>
        </div>

        <div v-if="v.latest_handover" class="handover-box" data-testid="handover-summary">
          <div class="handover-head">
            <strong>交接 {{ v.latest_handover.code }} · {{ v.latest_handover.status }}</strong>
            <span>受理人 {{ v.latest_handover.acceptor || '—' }} · {{ v.latest_handover.accepted_at || '' }}</span>
          </div>
          <p class="handover-counts">
            当场可放行 <b class="ok-text">{{ v.latest_handover.releaseable_box_nos.length }}</b> 箱；
            扣留 <b :class="v.latest_handover.blocked_box_nos.length ? 'err-text' : ''">{{ v.latest_handover.blocked_box_nos.length }}</b> 箱
            <span v-if="v.latest_handover.blocked_box_nos.length">（{{ v.latest_handover.blocked_box_nos.join('、') }}）</span>
          </p>
          <details v-if="hasReasons(v.latest_handover)">
            <summary>查看逐箱校验依据</summary>
            <ul class="decision-list">
              <li v-for="d in v.latest_handover.decisions" :key="d.box_no" :class="{ 'decision-blocked': !d.releaseable }">
                <code>{{ d.box_no }}</code> 验收 {{ d.accept_qty }} 箱
                <template v-if="d.deco_confirmed === true"> · 布置清单已确认搭建验收</template>
                <template v-else-if="d.deco_confirmed === false"> · 布置清单未确认验收</template>
                <span v-if="d.releaseable" class="ok-text"> → 可放行</span>
                <span v-else class="err-text"> → {{ d.reasons.join('；') }}</span>
              </li>
            </ul>
          </details>
        </div>

        <div class="correct-panel">
          <button
            class="link small"
            type="button"
            :data-testid="`toggle-correct-${v.code}`"
            @click="toggleCorrectPanel(v)"
          >
            {{ corrForm(v.code).open ? '收起更正面板' : '搭建负责人更正清单 / 预留' }}
          </button>
          <div v-if="corrForm(v.code).open" class="correct-form">
            <label>
              <span>更正箱号</span>
              <select v-model="corrForm(v.code).boxNo" :data-testid="`correct-select-${v.code}`">
                <option v-for="item in correctableItems(v)" :key="item.box_no" :value="item.box_no">
                  {{ item.box_no }}（{{ item.stage_label }}）{{ item.reserve ? '· 已预留' : '' }}
                </option>
              </select>
            </label>
            <label class="grow">
              <span>预留去向 / 更正原因</span>
              <input v-model="corrForm(v.code).reason" :data-testid="`correct-reason-${v.code}`"
                     placeholder="例如：下一场 DECO-YQ-20261203-B 布置预留" />
            </label>
            <button class="btn warn" type="button" :disabled="isBusy(v.code)"
                    :data-testid="`btn-correct-${v.code}`" @click="correctVehicle(v)">
              标记预留并卸车
            </button>
            <button class="btn ghost" type="button" :disabled="isBusy(v.code)"
                    :data-testid="`btn-unload-${v.code}`" @click="unloadVehicle(v)">仅卸下</button>
          </div>
        </div>

        <div class="vehicle-actions">
          <button class="btn" type="button" :disabled="isBusy(v.code) || v.counts.pending === 0"
                  :data-testid="`btn-load-selected-${v.code}`" @click="loadSelected(v)">
            装车勾选（{{ checkedPendingCount(v.code) }}）
          </button>
          <button class="btn" type="button" :disabled="isBusy(v.code) || v.counts.pending === 0"
                  :data-testid="`btn-load-all-${v.code}`" @click="loadAll(v)">
            全部装车（{{ v.counts.pending }}）
          </button>
          <button class="btn primary" type="button" :disabled="isBusy(v.code)"
                  :data-testid="`btn-accept-${v.code}`" @click="acceptHandover(v)">
            受理交接并校验
          </button>
          <button class="btn" type="button"
                  :disabled="isBusy(v.code) || !canDepart(v)"
                  :data-testid="`btn-depart-${v.code}`" @click="depart(v)">
            放行出门（{{ v.latest_handover?.releaseable_box_nos.length ?? 0 }}）
          </button>
          <label class="signer-field">
            <span>租方签收人</span>
            <input v-model="signerMap[v.code]" :data-testid="`signer-${v.code}`" />
          </label>
          <button class="btn success" type="button"
                  :disabled="isBusy(v.code) || v.counts.departed === 0"
                  :data-testid="`btn-sign-${v.code}`" @click="sign(v)">
            租方签收（{{ v.counts.departed }}）
          </button>
          <button v-if="replayMap[v.code]" class="btn ghost" type="button"
                  :disabled="isBusy(v.code)"
                  :data-testid="`btn-replay-${v.code}`" @click="replayLast(v)">
            断网补传上次操作
          </button>
        </div>
      </article>
    </div>

    <h3 class="section-title">实际箱号台账（含所属布置清单与销账状态）</h3>
    <div class="table-scroll">
      <table class="data-table" data-testid="box-ledger">
        <thead>
          <tr>
            <th>实际箱号</th><th>物料</th><th>规格</th><th>所属布置清单（归还时快照）</th>
            <th>验收数量</th><th>台账状态</th><th>车单</th><th>预留</th><th>销账单号</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="b in board?.boxes ?? []" :key="b.box_no" :data-testid="`ledger-row-${b.box_no}`">
            <td><code>{{ b.box_no }}</code></td>
            <td>{{ b.material }}</td>
            <td>{{ b.spec || '—' }}</td>
            <td>{{ b.deco_code }}<br /><span class="muted">{{ b.deco_name }}</span></td>
            <td>{{ b.accept_qty }} 箱<span v-if="b.accept_pieces"> / {{ b.accept_pieces }} 件</span> · {{ b.accept_result }}</td>
            <td><span class="stage-badge" :class="`box-state-${b.state}`">{{ b.state_label }}</span></td>
            <td>{{ b.vehicle_code || '—' }}</td>
            <td>
              <span v-if="b.reserve" class="reserve-tag">{{ b.reserve.for_deco || '下一场预留' }}</span>
              <span v-else class="muted">—</span>
            </td>
            <td>{{ b.writeoff_code || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h3 class="section-title">交接审计流水</h3>
    <div class="audit-panel" data-testid="audit-log">
      <p v-if="!board?.events.length" class="muted">暂无审计事件</p>
      <ul class="audit-list">
        <li v-for="e in board?.events ?? []" :key="`${e.event_id}-${e.id}`">
          <time>{{ e.at }}</time>
          <span class="audit-type">{{ eventTypeLabel(e.type) }}</span>
          <span class="audit-detail">{{ e.detail }}</span>
          <span v-if="e.vehicle_code" class="audit-vehicle">{{ e.vehicle_code }}</span>
        </li>
      </ul>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-vehicle-modal">
      <form class="modal wide" @submit.prevent="submitCreate">
        <h3>新建归还装车单（撤场车单）</h3>
        <p class="page-desc">撤场负责人按实际出库批次发单；勾选的箱号必须已在布置箱号台账中，且未在其它有效车单上。</p>
        <div class="create-grid">
          <label class="create-field"><span>车单编号（留空自动按车次生成）</span>
            <input v-model="createForm.code" data-testid="create-code" placeholder="CC-20261202-03" /></label>
          <label class="create-field"><span>车次序号（留空自动）</span>
            <input v-model.number="createForm.seq" data-testid="create-seq" type="number" min="1" placeholder="3" /></label>
          <label class="create-field"><span>司机</span>
            <input v-model="createForm.driver" data-testid="create-driver" placeholder="司机姓名" /></label>
          <label class="create-field"><span>车牌</span>
            <input v-model="createForm.plate" data-testid="create-plate" placeholder="如 浙A·D8266" /></label>
          <label class="create-field"><span>车型</span>
            <input v-model="createForm.vehicleType" data-testid="create-vehicle-type" placeholder="如 4.2m 厢式货车" /></label>
          <label class="create-field"><span>备注</span>
            <input v-model="createForm.remark" data-testid="create-remark" placeholder="本批次归还说明" /></label>
        </div>
        <div class="pick-boxes">
          <div class="pick-head">
            <span>选择本车关联的实际箱号（仅列出现场未挂有效车单的箱件）</span>
            <button class="link" type="button" @click="toggleAllCreateBoxes">
              {{ createSelected.length === createCandidates.length && createCandidates.length ? '清空选择' : '全选' }}
            </button>
          </div>
          <div class="pick-grid">
            <label v-for="b in createCandidates" :key="b.box_no" class="pick-item"
                   :class="{ picked: createSelected.includes(b.box_no) }">
              <input type="checkbox" :value="b.box_no" v-model="createSelected"
                     :data-testid="`create-pick-${b.box_no}`" />
              <code>{{ b.box_no }}</code>
              <span>{{ b.material }} · {{ b.deco_code }}</span>
              <span v-if="b.reserve" class="reserve-tag">预留</span>
            </label>
          </div>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create-vehicle" type="submit" :disabled="creating">
            {{ creating ? '发布中…' : `发布装车单（已选 ${createSelected.length} 箱）` }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>看板数据更新于 {{ board?.generated_at ?? '—' }} · 车单 {{ board?.vehicles.length ?? 0 }} 趟 · 箱号 {{ board?.boxes.length ?? 0 }} 个</span>
      <span>规则：只装车不算归还；同箱不重复出门；签收才销账；断网补传幂等不重扣。</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  getBoard,
  newSubmitId,
  postWithdrawal,
  type Board,
  type VehicleDto,
} from '@/api/withdrawal'

const board = ref<Board | null>(null)
const loading = ref(false)
const busyGlobal = ref(false)
const creating = ref(false)
const loadError = ref('')
const message = ref<{ kind: 'ok' | 'err'; text: string; replayed?: boolean } | null>(null)

const busyMap = reactive<Record<string, boolean>>({})
const checkedMap = reactive<Record<string, string[]>>({})
const signerMap = reactive<Record<string, string>>({})
const corrForms = reactive<Record<string, { open: boolean; boxNo: string; reason: string }>>({})
const replayMap = reactive<Record<string, { label: string; path: string; body: Record<string, unknown> }>>({})

const showCreate = ref(false)
const createForm = reactive({ code: '', seq: '' as string | number, driver: '', plate: '', vehicleType: '', remark: '' })
const createSelected = ref<string[]>([])

const createCandidates = computed(() =>
  (board.value?.boxes ?? []).filter((b) => b.state === 'on_site'),
)

function isBusy(code: string): boolean {
  return Boolean(busyMap[code])
}

function isChecked(code: string, boxNo: string): boolean {
  return (checkedMap[code] ?? []).includes(boxNo)
}

function toggleCheck(code: string, boxNo: string) {
  const list = (checkedMap[code] ??= [])
  const idx = list.indexOf(boxNo)
  if (idx >= 0) list.splice(idx, 1)
  else list.push(boxNo)
}

function checkedPendingCount(code: string): number {
  const vehicle = board.value?.vehicles.find((x) => x.code === code)
  if (!vehicle) return 0
  const checked = checkedMap[code] ?? []
  return vehicle.items.filter((i) => i.stage === 'pending' && checked.includes(i.box_no)).length
}

function corrForm(code: string) {
  if (!corrForms[code]) {
    const loaded = board.value?.vehicles
      .find((x) => x.code === code)?.items.filter((i) => i.stage === 'loaded') ?? []
    // 标准试演场景里 DJ-07 是复点要更正的下一场预留箱；其它车单回退到首个已装箱。
    const preferred = loaded.find((i) => i.box_no === 'DJ-07') ?? loaded[0]
    corrForms[code] = {
      open: false,
      boxNo: preferred?.box_no ?? '',
      reason: '下一场布置 DECO-YQ-20261203-B 湖畔花园「晨雾」布置预留，复点更正卸车',
    }
  }
  return corrForms[code]
}

function toggleCorrectPanel(v: VehicleDto) {
  const form = corrForm(v.code)
  form.open = !form.open
  if (!form.boxNo) {
    const loaded = v.items.filter((i) => i.stage === 'loaded')
    form.boxNo = loaded.find((i) => i.box_no === 'DJ-07')?.box_no
      ?? loaded[0]?.box_no ?? v.items[0]?.box_no ?? ''
  }
}

function correctableItems(v: VehicleDto) {
  return v.items.filter((i) => i.stage === 'loaded' || i.stage === 'pending')
}

function canDepart(v: VehicleDto): boolean {
  return Boolean(v.latest_handover && v.latest_handover.releaseable_box_nos.length > 0
    && v.counts.loaded + v.counts.departed > 0)
}

function statusTone(status: string): string {
  if (status.includes('签收')) return 'tone-signed'
  if (status.includes('离场')) return 'tone-departed'
  if (status.includes('受理')) return 'tone-accepted'
  if (status.includes('完成') || status.includes('装车中')) return 'tone-loaded'
  return 'tone-pending'
}

function correctionActionLabel(action: string): string {
  if (action === 'reserve_hold') return '标记下一场预留并卸车'
  if (action === 'unload' || action === 'remove') return '卸下回场'
  if (action === 'restore') return '解除预留重新纳入'
  return action
}

function eventTypeLabel(type: string): string {
  const labels: Record<string, string> = {
    vehicle_issued: '发布车单',
    driver_load: '司机装车',
    manifest_corrected: '清单更正',
    handover_requested: '交接请求',
    handover_accepted: '受理校验',
    gate_depart: '放行出门',
    rent_sign: '租方签收',
    box_registered: '箱号登记',
  }
  return labels[type] ?? type
}

function hasReasons(h: VehicleDto['latest_handover']): boolean {
  return Boolean(h && h.decisions.some((d) => d.reasons.length > 0))
}

function flash(kind: 'ok' | 'err', text: string, replayed = false) {
  message.value = { kind, text, replayed }
}

async function reload() {
  loading.value = true
  loadError.value = ''
  try {
    board.value = await getBoard()
    for (const v of board.value.vehicles) {
      if (!signerMap[v.code]) signerMap[v.code] = board.value.context.rent_signer || '租方签收人'
    }
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '看板读取失败'
  } finally {
    loading.value = false
  }
}

async function runVehicleAction(
  v: VehicleDto,
  actionKey: string,
  path: string,
  body: Record<string, unknown>,
  replayLabel: string,
) {
  busyMap[v.code] = true
  message.value = null
  try {
    const result = await postWithdrawal(path, body)
    if (!result.ok) {
      flash('err', result.message)
      return
    }
    flash('ok', result.message, Boolean(result.replayed))
    replayMap[v.code] = { label: replayLabel, path, body: { ...body } }
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '操作失败')
  } finally {
    busyMap[v.code] = false
  }
}

async function resetDemo() {
  busyGlobal.value = true
  message.value = null
  try {
    board.value = await postWithdrawal('/reset-demo') as unknown as Board
    checkedMap && Object.keys(checkedMap).forEach((k) => delete checkedMap[k])
    Object.keys(replayMap).forEach((k) => delete replayMap[k])
    flash('ok', '已重置为标准试演场景：第1车 12 箱灯架已装车，DJ-07 待更正为下一场预留，第2车 4 箱待装。')
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '重置失败')
  } finally {
    busyGlobal.value = false
  }
}

function openCreate() {
  createForm.code = ''
  createForm.seq = ''
  createForm.driver = ''
  createForm.plate = ''
  createForm.vehicleType = ''
  createForm.remark = ''
  createSelected.value = []
  message.value = null
  showCreate.value = true
}

function toggleAllCreateBoxes() {
  const all = createCandidates.value.map((b) => b.box_no)
  createSelected.value = createSelected.value.length === all.length ? [] : [...all]
}

async function submitCreate() {
  if (!createSelected.value.length) {
    flash('err', '请至少勾选一个实际箱号')
    return
  }
  creating.value = true
  message.value = null
  try {
    const body: Record<string, unknown> = {
      submit_id: newSubmitId('create'),
      box_nos: [...createSelected.value],
      driver: createForm.driver || undefined,
      plate: createForm.plate || undefined,
      vehicle_type: createForm.vehicleType || undefined,
      remark: createForm.remark || undefined,
    }
    if (createForm.code.trim()) body.code = createForm.code.trim()
    if (createForm.seq !== '' && Number(createForm.seq) > 0) body.seq = Number(createForm.seq)
    const result = await postWithdrawal('/vehicles', body)
    if (!result.ok) {
      flash('err', result.message)
      return
    }
    showCreate.value = false
    flash('ok', result.message, Boolean(result.replayed))
    await reload()
  } catch (error) {
    flash('err', error instanceof Error ? error.message : '车单发布失败')
  } finally {
    creating.value = false
  }
}

function loadSelected(v: VehicleDto) {
  const picked = (checkedMap[v.code] ?? []).filter((no) =>
    v.items.some((i) => i.box_no === no && i.stage === 'pending'))
  if (!picked.length) {
    flash('err', '请先勾选本车「待装」箱件；或直接使用「全部装车」')
    return
  }
  void runVehicleAction(v, 'load-selected', `/vehicles/${v.code}/load`, {
    submit_id: newSubmitId(`load-sel-${v.code}`),
    actor: v.driver,
    box_nos: picked,
  }, '装车上报')
}

function loadAll(v: VehicleDto) {
  void runVehicleAction(v, 'load-all', `/vehicles/${v.code}/load`, {
    submit_id: newSubmitId(`load-all-${v.code}`),
    actor: v.driver,
  }, '装车上报')
}

function correctVehicle(v: VehicleDto) {
  const form = corrForm(v.code)
  if (!form.boxNo) {
    flash('err', '请选择要更正的箱号')
    return
  }
  void runVehicleAction(v, 'correct', `/vehicles/${v.code}/correct`, {
    submit_id: newSubmitId(`correct-${v.code}`),
    actor: board.value?.context.deco_owner || '周磊',
    changes: [{
      box_no: form.boxNo,
      action: 'reserve_hold',
      reserve_for: form.reason || '下一场布置',
      reason: form.reason || '下一场布置预留，复点更正卸车',
    }],
  }, '清单更正')
}

function unloadVehicle(v: VehicleDto) {
  const form = corrForm(v.code)
  if (!form.boxNo) {
    flash('err', '请选择要卸下的箱号')
    return
  }
  void runVehicleAction(v, 'unload', `/vehicles/${v.code}/correct`, {
    submit_id: newSubmitId(`unload-${v.code}`),
    actor: board.value?.context.deco_owner || '周磊',
    changes: [{ box_no: form.boxNo, action: 'unload', reason: form.reason || '搭建负责人更正卸下' }],
  }, '清单更正')
}

function acceptHandover(v: VehicleDto) {
  void runVehicleAction(v, 'accept', `/vehicles/${v.code}/accept`, {
    submit_id: newSubmitId(`accept-${v.code}`),
    acceptor: board.value?.context.deco_owner || '周磊',
  }, '受理校验')
}

function depart(v: VehicleDto) {
  void runVehicleAction(v, 'depart', `/vehicles/${v.code}/depart`, {
    submit_id: newSubmitId(`depart-${v.code}`),
    actor: '门岗放行',
  }, '放行出门')
}

function sign(v: VehicleDto) {
  void runVehicleAction(v, 'sign', `/vehicles/${v.code}/sign`, {
    submit_id: newSubmitId(`sign-${v.code}`),
    signer: signerMap[v.code] || board.value?.context.rent_signer || '租方签收人',
  }, '租方签收')
}

function replayLast(v: VehicleDto) {
  const last = replayMap[v.code]
  if (!last) return
  void runVehicleAction(v, 'replay', last.path, { ...last.body, submit_id: last.body.submit_id }, last.label)
}

onMounted(reload)
</script>

<style scoped>
.withdrawal-page { --wd-brand: #175849; }
.context-strip {
  display: flex; flex-wrap: wrap; gap: 8px 22px;
  background: #fff; border: 1px solid var(--border); border-left: 4px solid var(--wd-brand);
  border-radius: 10px; padding: 10px 14px; font-size: 13px; color: #344e40; margin-bottom: 14px;
}
.context-strip b { color: #192e27; margin-right: 6px; }
.withdrawal-stats { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
.tone-pending { color: #b45309; }
.tone-loaded { color: #1d4ed8; }
.tone-departed { color: #7c3aed; }
.tone-signed { color: #15803d; }
.tone-reserve { color: #b42318; }
.section-title { font-size: 17px; margin: 22px 0 10px; color: #192e27; }
.action-message {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  border-radius: 8px; padding: 10px 14px; font-size: 13px; margin: 0 0 12px;
  background: #ecfdf3; border: 1px solid #abefc6; color: #067647;
}
.action-message.err { background: #fef3f2; border-color: #fecdca; color: #b42318; }
.replay-tag {
  font-style: normal; font-size: 11px; background: #e0e7ff; color: #3730a3;
  border-radius: 999px; padding: 2px 8px;
}
.board-scroll {
  display: grid; grid-auto-flow: column; grid-auto-columns: minmax(420px, 1fr);
  gap: 14px; overflow-x: auto; padding-bottom: 10px; align-items: start;
}
.vehicle-card {
  background: #fff; border: 1px solid var(--border); border-radius: 12px;
  padding: 14px; display: flex; flex-direction: column; gap: 10px;
  box-shadow: 0 1px 3px rgb(16 24 40 / 6%);
}
.vehicle-card[data-status="已签收"] { border-top: 3px solid #15803d; }
.vehicle-card[data-status="已离场"] { border-top: 3px solid #7c3aed; }
.vehicle-card[data-status="交接已受理"] { border-top: 3px solid #1d4ed8; }
.vehicle-head { display: flex; flex-direction: column; gap: 4px; }
.vehicle-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.seq-badge { background: var(--wd-brand); color: #fff; border-radius: 6px; padding: 2px 8px; font-size: 12px; font-weight: 700; }
.vehicle-code { font-family: "IBM Plex Mono", monospace; font-weight: 700; font-size: 15px; }
.status-badge { margin-left: auto; font-size: 12px; border-radius: 999px; padding: 2px 10px; background: #f0f2f5; color: #475467; }
.status-badge.tone-pending { background: #fef3c7; color: #92400e; }
.status-badge.tone-loaded { background: #dbeafe; color: #1e40af; }
.status-badge.tone-accepted { background: #e0e7ff; color: #3730a3; }
.status-badge.tone-departed { background: #ede9fe; color: #5b21b6; }
.status-badge.tone-signed { background: #dcfce7; color: #166534; }
.vehicle-meta { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: var(--muted); }
.vehicle-remark { margin: 0; font-size: 12px; color: #50665e; }
.count-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12px; border-radius: 999px; padding: 3px 10px; border: 1px solid transparent; }
.chip-pending { background: #fff7ed; border-color: #fed7aa; color: #9a3412; }
.chip-loaded { background: #eff6ff; border-color: #bfdbfe; color: #1d4ed8; }
.chip-departed { background: #f5f3ff; border-color: #ddd6fe; color: #6d28d9; }
.chip-signed { background: #f0fdf4; border-color: #bbf7d0; color: #15803d; }
.box-list { list-style: none; margin: 0; padding: 0; max-height: 260px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; }
.box-row { display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-bottom: 1px solid #f0f2f5; font-size: 12.5px; }
.box-row:last-child { border-bottom: 0; }
.box-row[data-stage="signed"] { background: #f6fef9; }
.box-row[data-stage="departed"] { background: #faf8ff; }
.box-check input { width: 15px; height: 15px; }
.box-no { font-family: "IBM Plex Mono", monospace; font-weight: 700; min-width: 52px; }
.box-mat { color: #50665e; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.stage-badge { font-size: 11px; border-radius: 4px; padding: 1px 7px; white-space: nowrap; background: #eef2f0; color: #475467; }
.stage-pending, .box-state-on_site { background: #fef3c7; color: #92400e; }
.stage-loaded, .box-state-loaded { background: #dbeafe; color: #1e40af; }
.stage-departed, .box-state-departed { background: #ede9fe; color: #5b21b6; }
.stage-signed, .box-state-returned { background: #dcfce7; color: #166534; }
.reserve-tag { font-size: 11px; background: #fee4e2; color: #b42318; border-radius: 4px; padding: 1px 7px; white-space: nowrap; }
.writeoff-tag { font-size: 11px; background: #d1fadf; color: #067647; border-radius: 4px; padding: 1px 7px; white-space: nowrap; }
.box-empty { padding: 12px; color: var(--muted); font-size: 12px; text-align: center; }
.correction-log { background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: 8px 10px; }
.correction-line { margin: 0 0 4px; font-size: 12px; color: #92400e; }
.correction-line:last-child { margin-bottom: 0; }
.handover-box { background: #f8fafc; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 12.5px; }
.handover-head { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; color: #344e40; }
.handover-counts { margin: 6px 0; }
.ok-text { color: #15803d; font-weight: 700; }
.err-text { color: #b42318; font-weight: 700; }
.decision-list { margin: 6px 0 0; padding-left: 18px; max-height: 180px; overflow-y: auto; }
.decision-list li { margin-bottom: 4px; line-height: 1.5; }
.decision-blocked { color: #b42318; }
.correct-panel { border-top: 1px dashed var(--border); padding-top: 8px; }
.link.small { font-size: 12.5px; }
.correct-form { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-end; margin-top: 8px; }
.correct-form label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--muted); }
.correct-form label.grow { flex: 1; min-width: 180px; }
.correct-form select, .correct-form input { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 8px; font: inherit; font-size: 13px; min-height: 36px; }
.btn.warn { background: #b54708; border-color: #b54708; color: #fff; }
.btn.success { background: #15803d; border-color: #15803d; color: #fff; }
.vehicle-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; border-top: 1px dashed var(--border); padding-top: 10px; }
.vehicle-actions .btn { min-height: 36px; padding: 6px 10px; font-size: 12.5px; }
.signer-field { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
.signer-field input { width: 96px; border: 1px solid #9eafa4; border-radius: 6px; padding: 6px 8px; font: inherit; font-size: 12.5px; min-height: 36px; }
.audit-panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
.audit-list { list-style: none; margin: 0; padding: 0; max-height: 300px; overflow-y: auto; }
.audit-list li { display: grid; grid-template-columns: 148px 96px 1fr auto; gap: 10px; padding: 7px 0; border-bottom: 1px solid #f0f2f5; font-size: 12.5px; align-items: baseline; }
.audit-list time { color: var(--muted); font-family: "IBM Plex Mono", monospace; font-size: 11.5px; }
.audit-type { background: #e6ede7; color: #344e40; border-radius: 4px; padding: 1px 8px; font-size: 11.5px; justify-self: start; white-space: nowrap; }
.audit-detail { color: #1f2937; line-height: 1.5; }
.audit-vehicle { font-family: "IBM Plex Mono", monospace; color: var(--muted); font-size: 11.5px; white-space: nowrap; }
.modal.wide { width: min(860px, 100%); }
.create-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 0 14px; }
.pick-boxes { margin: 8px 0 14px; border: 1px solid var(--border); border-radius: 8px; padding: 10px; }
.pick-head { display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; color: var(--muted); margin-bottom: 8px; }
.pick-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 6px; max-height: 220px; overflow-y: auto; }
.pick-item { display: flex; align-items: center; gap: 8px; border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 12.5px; cursor: pointer; }
.pick-item.picked { border-color: var(--wd-brand); background: #f0f7f3; }
.pick-item code { font-weight: 700; }
.pick-item span { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.muted { color: var(--muted); font-size: 12px; }
@media (max-width: 720px) {
  .board-scroll { grid-auto-columns: minmax(320px, 88vw); }
  .audit-list li { grid-template-columns: 1fr; gap: 2px; }
  .create-grid { grid-template-columns: 1fr; }
  .signer-field { width: 100%; }
  .signer-field input { flex: 1; }
}
</style>
