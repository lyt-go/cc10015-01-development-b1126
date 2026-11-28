<template>
  <section class="page" data-module="station_candidate">
    <header class="page-head">
      <div>
        <h2>站位候选单 · 布设工作流</h2>
        <p class="page-desc">
          按航次计划预览布设：同号站位只收录本航次，已作业站位留在航次历史禁止重布；
          领队建单后可在下发前受理计划组更正，布设受理后再下发班组。
        </p>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="loadPreview">
      <label class="filter-item">
        <span>航次编号</span>
        <input v-model="cruiseNo" data-testid="preview-cruise" placeholder="如 CRUI-0001" required />
      </label>
      <label class="filter-item">
        <span>班组</span>
        <input v-model="team" data-testid="preview-team" placeholder="如 甲班" />
      </label>
      <button class="btn primary" data-testid="preview" type="submit">按航次预览</button>
      <button class="btn ghost" type="button" data-testid="handoff" @click="loadHandoff">续班查询</button>
    </form>

    <p v-if="message" class="status-legend" data-testid="workflow-message">{{ message }}</p>

    <div v-if="preview" class="candidate-board">
      <article class="stat-card">
        <span class="stat-label">本航次可收录</span>
        <strong class="stat-value">{{ preview.included_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">排除（已作业/他航次）</span>
        <strong class="stat-value">{{ preview.excluded_count }}</strong>
      </article>
    </div>

    <template v-if="preview">
      <h3>候选站位（{{ preview.included.length }}）</h3>
      <table class="data-table">
        <thead>
          <tr>
            <th>选择</th><th>站位编号</th><th>经纬度坐标</th><th>采用坐标版本</th>
            <th>当前状态</th><th>同号点所在其他航次</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in preview.included" :key="String(item.station_id)">
            <td><input v-model="chosenIds" :value="item.station_id" type="checkbox"
              :data-testid="`pick-${item.station_id}`" /></td>
            <td>{{ item['站位编号'] }}</td>
            <td>{{ item['经纬度坐标'] }}</td>
            <td>{{ item['采用坐标版本'] }}</td>
            <td>{{ item['当前状态'] }}</td>
            <td>{{ (item['同号点所在其他航次'] || []).join('、') || '—' }}</td>
          </tr>
        </tbody>
      </table>

      <form class="filter-bar" @submit.prevent="submitCandidate">
        <label class="filter-item">
          <span>领队</span>
          <input v-model="leader" data-testid="leader" placeholder="领队姓名" />
        </label>
        <button class="btn primary" data-testid="submit-candidate" type="submit">
          提交候选单给{{ team || '班组' }}
        </button>
      </form>

      <template v-if="preview.excluded.length">
        <h3>排除站位（不会进入候选单）</h3>
        <table class="data-table">
          <thead><tr><th>站位编号</th><th>经纬度坐标</th><th>排除原因</th></tr></thead>
          <tbody>
            <tr v-for="item in preview.excluded" :key="String(item.station_id)">
              <td>{{ item['站位编号'] }}</td>
              <td>{{ item['经纬度坐标'] }}</td>
              <td>{{ item['原因'] }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </template>

    <h3>候选单列表与流转</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>候选单号</th><th>航次编号</th><th>班组</th><th>领队</th>
          <th>当前状态</th><th>可执行动作</th><th>计划组更正（下发前）</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in sheets" :key="String(row.id)" :data-status="String(row.status)">
          <td>{{ row['候选单号'] }}</td>
          <td>{{ row['航次编号'] }}</td>
          <td>{{ row['下发班组'] }}</td>
          <td>{{ row['领队'] }}</td>
          <td>{{ row.status }}<small v-if="row['复核原因']">（{{ row['复核原因'] }}）</small></td>
          <td class="row-actions">
            <button v-for="action in sheetActions(row.status)" :key="action" class="link" type="button"
              :data-testid="`sheet-action-${row.id}-${action}`" @click="doSheetAction(row, action)">
              {{ action }}
            </button>
          </td>
          <td>
            <template v-if="row.status === '待下发'">
              <input v-model="removeMap[row.id]" data-testid="remove-reason"
                placeholder="站位id,更正原因" style="min-width:220px" />
              <button class="link" type="button" :data-testid="`remove-${row.id}`"
                @click="doRemove(row)">移出站位</button>
            </template>
            <span v-else>已受理/下发，受改线影响请转复核</span>
          </td>
        </tr>
      </tbody>
    </table>

    <h3>设备指派与领用（凭本次指派查资格）</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>指派编号</th><th>航次编号</th><th>班组</th><th>站位编号</th>
          <th>设备名称</th><th>状态</th><th>领用 / 退配改派</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="asn in assignments" :key="String(asn.id)">
          <td>{{ asn['指派编号'] }}</td>
          <td>{{ asn['航次编号'] }}</td>
          <td>{{ asn['班组'] }}</td>
          <td>{{ asn['站位编号'] }}</td>
          <td>{{ asn['设备名称'] }}</td>
          <td>{{ asn.status }}<small v-if="asn['失效原因']">（{{ asn['失效原因'] }}）</small></td>
          <td class="row-actions">
            <button class="link" type="button" :data-testid="`req-${asn.id}`"
              @click="doRequisition(asn)">申请领用</button>
            <button v-if="asn.status === '有效'" class="link" type="button"
              :data-testid="`withdraw-${asn.id}`" @click="doAssignmentAction(asn, '退配')">退配</button>
            <button v-if="asn.status === '有效'" class="link" type="button"
              :data-testid="`reassign-${asn.id}`" @click="doAssignmentAction(asn, '改派')">改派</button>
          </td>
        </tr>
      </tbody>
    </table>

    <h3>改线 · 调查范围变更（重新判定坐标）</h3>
    <form class="filter-bar" @submit.prevent="doScopeChange">
      <label class="filter-item">
        <span>生效候选单id</span>
        <input v-model.number="scopeForm.effective_candidate_id" data-testid="scope-sheet"
          placeholder="一次变更关联一份生效布设" required />
      </label>
      <label class="filter-item">
        <span>站位id</span>
        <input v-model.number="scopeForm.station_id" data-testid="scope-station" required />
      </label>
      <label class="filter-item">
        <span>新坐标</span>
        <input v-model="scopeForm.coord" data-testid="scope-coord" placeholder="如 119.5000E,25.5000N" required />
      </label>
      <label class="filter-item">
        <span>变更原因</span>
        <input v-model="scopeForm.reason" data-testid="scope-reason" placeholder="如 避让渔业区改线" required />
      </label>
      <button class="btn primary" data-testid="scope-submit" type="submit">提交范围变更</button>
    </form>

    <h3>已发出的派发回执（保留原坐标）</h3>
    <table class="data-table">
      <thead>
        <tr><th>站位编号</th><th>班组</th><th>回执坐标</th><th>回执坐标版本</th><th>状态</th><th>复核原因</th></tr>
      </thead>
      <tbody>
        <tr v-for="r in receipts" :key="String(r.id)">
          <td>{{ r['站位编号'] }}</td>
          <td>{{ r['班组'] }}</td>
          <td>{{ r['回执坐标'] }}</td>
          <td>{{ r['回执坐标版本'] }}</td>
          <td>{{ r['状态'] }}</td>
          <td>{{ r['复核原因'] || '—' }}</td>
        </tr>
        <tr v-if="!receipts.length"><td colspan="6" class="empty-state">暂无派发回执</td></tr>
      </tbody>
    </table>

    <footer class="page-foot">
      <span v-if="errorMessage" class="error-text" data-testid="workflow-error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  applyScopeChange,
  createCandidate,
  createRequisition,
  fetchReceipts,
  fetchHandoff,
  listEntries,
  previewCandidates,
  removeCandidateStation,
  runAction,
  type CandidatePreview,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const cruiseNo = ref('CRUI-0001')
const team = ref('甲班')
const leader = ref('领队张')
const preview = ref<CandidatePreview | null>(null)
const chosenIds = ref<number[]>([])
const sheets = ref<EntryRow[]>([])
const assignments = ref<EntryRow[]>([])
const receipts = ref<EntryRow[]>([])
const message = ref('')
const errorMessage = ref('')
const removeMap = ref<Record<number, string>>({})
const scopeForm = ref({ effective_candidate_id: 0, station_id: 0, coord: '', reason: '' })

const ACTION_BY_STATUS: Record<string, string[]> = {
  待下发: ['布设受理'],
  已受理: ['下发班组'],
  已下发: ['转复核'],
  复核中: ['复核通过'],
}

function sheetActions(status: string): string[] {
  return ACTION_BY_STATUS[status] ?? []
}

async function loadPreview() {
  errorMessage.value = ''
  try {
    preview.value = await previewCandidates(cruiseNo.value)
    chosenIds.value = preview.value.included.map((i) => Number(i.station_id))
    await Promise.all([loadSheets(), loadAssignments(), loadReceipts()])
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '预览失败'
  }
}

async function loadSheets() {
  const payload = await listEntries('station_candidate', { 航次编号: cruiseNo.value })
  sheets.value = payload.items
}

async function loadAssignments() {
  const payload = await listEntries('equipment_assignment', { 航次编号: cruiseNo.value })
  assignments.value = payload.items
}

async function loadReceipts() {
  const payload = await fetchReceipts(cruiseNo.value)
  receipts.value = payload.items as EntryRow[]
}

async function submitCandidate() {
  errorMessage.value = ''
  if (!chosenIds.value.length) {
    errorMessage.value = '至少选择一个候选站位'
    return
  }
  const r = await createCandidate({
    cruise_no: cruiseNo.value,
    team: team.value,
    leader: leader.value,
    station_ids: chosenIds.value,
  })
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
  await loadSheets()
}

async function doRemove(row: EntryRow) {
  errorMessage.value = ''
  const raw = removeMap.value[Number(row.id)] ?? ''
  const [sidText, ...rest] = raw.split(',')
  const stationId = Number(sidText.trim())
  if (!stationId) {
    errorMessage.value = '请按「站位id,更正原因」填写移出信息'
    return
  }
  const r = await removeCandidateStation(Number(row.id), stationId, rest.join(',').trim() || '计划组更正移出')
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
  await loadPreview()
}

async function doSheetAction(row: EntryRow, action: string) {
  errorMessage.value = ''
  const r = await runAction('station_candidate', Number(row.id), action)
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
  await Promise.all([loadSheets(), loadAssignments(), loadReceipts()])
}

async function doAssignmentAction(row: EntryRow, action: string) {
  errorMessage.value = ''
  const r = await runAction('equipment_assignment', Number(row.id), action)
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
  await loadAssignments()
}

async function doRequisition(row: EntryRow) {
  errorMessage.value = ''
  const r = await createRequisition({
    assignment_id: Number(row.id),
    cruise_no: cruiseNo.value,
    team: team.value,
    receiver: `${team.value}领料员`,
  })
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
}

async function doScopeChange() {
  errorMessage.value = ''
  const r = await applyScopeChange({
    cruise_no: cruiseNo.value,
    reason: scopeForm.value.reason,
    effective_candidate_id: scopeForm.value.effective_candidate_id,
    changes: [{ station_id: scopeForm.value.station_id, 经纬度坐标: scopeForm.value.coord }],
  })
  message.value = r.message
  if (!r.ok) errorMessage.value = r.message
  await Promise.all([loadPreview(), loadSheets(), loadAssignments(), loadReceipts()])
}

async function loadHandoff() {
  errorMessage.value = ''
  try {
    const handoff = await fetchHandoff(cruiseNo.value, team.value)
    message.value = handoff['下一步提示']
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '续班查询失败'
  }
}

onMounted(loadPreview)
</script>
