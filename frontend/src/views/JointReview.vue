<template>
  <section class="page joint-review">
    <header class="page-head">
      <div>
        <h2>联合巡查合并审核</h2>
        <p class="page-desc">
          两队对同一次目击的报告合并到一张审核单；样本采集使用实际采用的证据来源，
          原盒交接以实际持盒人的签收为准。
        </p>
      </div>
      <div class="page-actions">
        <input
          v-model="batchKey"
          class="inline-input"
          data-testid="batch-key"
          placeholder="联合巡查批次"
        />
        <button class="btn" data-testid="create-sheet" type="button" @click="createSheet">
          生成合并审核单
        </button>
        <button class="btn" data-testid="refresh" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <p v-if="message" class="notice" data-testid="message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</p>
    <div v-if="loading" class="loading">加载中…</div>

    <template v-else-if="sheet">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">合并审核单</span>
          <strong class="stat-value">{{ sheet.sheet_no }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">批次内单据数</span>
          <strong class="stat-value" data-testid="sheet-count">{{ sheet.sheet_count_for_batch }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">首次目击计数</span>
          <strong class="stat-value" data-testid="first-count">{{ firstSighting?.count ?? '—' }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">独立目击计数</span>
          <strong class="stat-value" data-testid="independent-count">{{ independentTotal }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">未办联</span>
          <strong class="stat-value" data-testid="unfinished-count">{{ sheet.uncompleted_requests.length }}</strong>
        </article>
      </div>

      <p class="status-legend">
        <span class="legend-item">状态：{{ sheet.status }}</span>
        <span class="legend-item">批次：{{ sheet.batch_key }}</span>
        <span class="legend-item">重复提交：{{ sheet.duplicate_submissions }} 次（仅保留一张单）</span>
      </p>

      <section class="cross-section">
        <h3>目击分组</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>目击标识</th>
              <th>报告队伍</th>
              <th>报告份数</th>
              <th>采用计数</th>
              <th>报告数量合计</th>
              <th>证据采集号</th>
              <th>原盒</th>
              <th>采用状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="group in sheet.groups"
              :key="group.sighting_key"
              :data-testid="`group-${group.sighting_key}`"
            >
              <td>{{ group.sighting_key }}</td>
              <td>{{ group.teams.join('、') }}</td>
              <td>{{ group.report_count }}</td>
              <td>{{ group.count }}</td>
              <td>{{ group.raw_sum }}</td>
              <td>{{ group.evidence_collection_no ?? '—' }}</td>
              <td>{{ group.evidence_box_no ?? '—' }}</td>
              <td>{{ group.status }}</td>
              <td class="row-actions">
                <button
                  class="link"
                  type="button"
                  :data-testid="`adopt-${group.sighting_key}`"
                  :disabled="!group.evidence_eligible"
                  :title="group.evidence_eligible ? '提交采用' : group.evidence_note"
                  @click="adopt(group)"
                >
                  提交采用
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <p class="hint">
          同一次目击的多份报告只计一次（报告数量合计仅供参考）；归属待核的证据不能作为合并依据。
        </p>
      </section>

      <section class="cross-section">
        <h3>原盒保管与封条</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>原盒</th>
              <th>采集号</th>
              <th>样本</th>
              <th>归属核实</th>
              <th>当前保管人</th>
              <th>状态</th>
              <th>原封条</th>
              <th>核实归属</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="box in sheet.boxes" :key="box.box_no" :data-testid="`box-${box.box_no}`">
              <td>{{ box.box_no }}</td>
              <td>{{ box.collection_no }}</td>
              <td>{{ box.sample_no }}</td>
              <td>{{ box.verified ? '已核' : '待核' }}</td>
              <td data-testid="`box-holder-${box.box_no}`">{{ box.holder }}</td>
              <td>{{ box.state }}</td>
              <td>{{ box.seal_no }}（{{ box.seal_intact ? '完好' : '破损' }}）</td>
              <td class="row-actions">
                <input
                  v-model="verifyValues[box.box_no]"
                  class="inline-input"
                  :data-testid="`verify-input-${box.box_no}`"
                  :disabled="box.verified"
                  placeholder="按采集号核实"
                />
                <button
                  class="link"
                  type="button"
                  :data-testid="`verify-${box.box_no}`"
                  :disabled="box.verified"
                  @click="verifyBox(box)"
                >
                  确认签收
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="cross-section">
        <h3>用样安排（同一盒原物只有一份）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>凭证</th>
              <th>类型</th>
              <th>申请人／经办人</th>
              <th>原始凭证</th>
              <th>目的地</th>
              <th>状态</th>
              <th>说明</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="request in sheet.custody_requests" :key="request.id" :data-testid="`request-${request.slip_no}`">
              <td>{{ request.slip_no }}</td>
              <td>{{ request.kind }}</td>
              <td>{{ request.applicant }}</td>
              <td>{{ request.slip_type }}{{ request.slip_approved ? '（已获批）' : '（未获批）' }}</td>
              <td>{{ request.destination }}</td>
              <td>{{ request.status }}</td>
              <td>{{ request.note }}</td>
              <td class="row-actions">
                <button
                  class="link"
                  type="button"
                  :data-testid="`handover-${request.slip_no}`"
                  :disabled="!['已受理', '待办'].includes(request.status)"
                  @click="handover(request)"
                >
                  办理交接
                </button>
                <button
                  class="link"
                  type="button"
                  :data-testid="`complete-${request.slip_no}`"
                  :disabled="request.status !== '执行中'"
                  @click="complete(request)"
                >
                  {{ request.kind === '封存会签' ? '会签结束解除封存' : '现场交回' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="filter-bar">
          <label class="filter-item">
            <span>封条查验方式</span>
            <select v-model="sealCheck" data-testid="seal-check">
              <option value="原封条">原封条</option>
              <option value="照片">照片</option>
            </select>
          </label>
          <label class="filter-item">
            <span>实际签收人</span>
            <input v-model="signedBy" data-testid="signed-by" placeholder="实际持盒人" />
          </label>
          <button class="btn" data-testid="reopen" type="button" @click="reopen">重新打开原单</button>
          <button class="btn" data-testid="resubmit" type="button" @click="resubmit">重送未办联</button>
          <button class="btn" data-testid="schedule-next" type="button" @click="scheduleNext">按签收安排下一次</button>
        </div>
      </section>

      <section class="cross-section">
        <h3>拟并入的迟到报告</h3>
        <div class="filter-bar">
          <label class="filter-item">
            <span>观测记录ID</span>
            <input v-model="lateReportId" data-testid="late-report-id" placeholder="如 7" />
          </label>
          <button class="btn" data-testid="attach-report" type="button" @click="attachReport">
            并入原单
          </button>
        </div>
      </section>

      <section class="cross-section">
        <h3>物种观测审核详情</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>观测ID</th>
              <th>采用时间</th>
              <th>采用计数</th>
              <th>证据采集号</th>
              <th>当前持盒人</th>
              <th>最近签收人</th>
              <th>交接记录数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="detail in reviewDetails" :key="detail.observation_id" :data-testid="`detail-${detail.observation_id}`">
              <td>{{ detail.observation_id }}</td>
              <td>{{ detail.detail?.审核详情?.采用时间 ?? '—' }}</td>
              <td>{{ detail.detail?.审核详情?.采用数量 ?? '—' }}</td>
              <td>{{ detail.detail?.审核详情?.证据来源?.采集号 ?? '—' }}</td>
              <td>{{ detail.detail?.审核详情?.当前持盒人 ?? '—' }}</td>
              <td>{{ detail.detail?.审核详情?.最近签收人 ?? '—' }}</td>
              <td>{{ detail.detail?.审核详情?.原盒交割?.length ?? 0 }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  adoptJointSighting,
  attachJointReport,
  completeJointHandover,
  createJointSheet,
  getJointSheet,
  handoverJointBox,
  listJointSheets,
  loadObservationReviewDetail,
  reopenJointSheet,
  resubmitJointRequests,
  scheduleJointNext,
  verifyJointBox,
} from '@/api/backend-service'

type Sheet = Record<string, any>

const loading = ref(true)
const message = ref('')
const errorMessage = ref('')
const sheet = ref<Sheet | null>(null)
const reviewDetails = ref<any[]>([])
const batchKey = ref('JB-2026-1201-AM')
const lateReportId = ref('7')
const sealCheck = ref('原封条')
const signedBy = ref('接班巡查员孙浩')
const verifyValues = ref<Record<string, string>>({})

const firstSighting = computed(() =>
  sheet.value?.groups?.find((group: Sheet) => !group.independent) ?? null,
)
const independentTotal = computed(
  () =>
    sheet.value?.groups
      ?.filter((group: Sheet) => group.independent)
      .reduce((sum: number, group: Sheet) => sum + Number(group.count || 0), 0) ?? 0,
)

function applyResult(result: any) {
  if (!result.ok) {
    errorMessage.value = result.message
    return false
  }
  message.value = result.message
  if (result.sheet) sheet.value = result.sheet
  return true
}

async function loadDetails(target: Sheet) {
  const ids = new Set<number>()
  for (const group of target?.groups ?? []) {
    for (const id of group.observation_ids ?? []) ids.add(Number(id))
  }
  const details: any[] = []
  for (const id of ids) {
    try {
      details.push(await loadObservationReviewDetail(id))
    } catch {
      /* 单条详情读取失败不影响整页 */
    }
  }
  reviewDetails.value = details.sort((a, b) => a.observation_id - b.observation_id)
}

async function run(action: () => Promise<any>) {
  errorMessage.value = ''
  message.value = ''
  try {
    applyResult(await action())
    if (sheet.value) await loadDetails(sheet.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listJointSheets()
    const first = payload.items?.[0]
    if (!first) {
      sheet.value = null
      reviewDetails.value = []
      return
    }
    const detail = await getJointSheet(first.id)
    sheet.value = detail.sheet
    await loadDetails(detail.sheet)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '合并审核单读取失败'
  } finally {
    loading.value = false
  }
}

function createSheet() {
  return run(async () => {
    const result = await createJointSheet(batchKey.value)
    if (result.sheet) {
      const detail = await getJointSheet(result.sheet.id)
      sheet.value = detail.sheet
    }
    return result
  })
}

function adopt(group: Sheet) {
  return run(() => adoptJointSighting(sheet.value!.id, group.sighting_key))
}

function verifyBox(box: Sheet) {
  const value = verifyValues.value[box.box_no] || box.collection_no
  return run(() => verifyJointBox(sheet.value!.id, box.box_no, value, '样本员周岚'))
}

function handover(request: Sheet) {
  return run(() =>
    handoverJointBox(request.id, sealCheck.value, '样本员周岚', signedBy.value),
  )
}

function complete(request: Sheet) {
  const action = request.kind === '封存会签' ? '会签结束解除封存' : '现场交回'
  return run(() =>
    completeJointHandover(request.id, action, sealCheck.value, '样本员周岚', signedBy.value),
  )
}

function reopen() {
  return run(() => reopenJointSheet(sheet.value!.id))
}

function resubmit() {
  return run(() => resubmitJointRequests(sheet.value!.id))
}

function scheduleNext() {
  return run(() => scheduleJointNext(sheet.value!.id, signedBy.value))
}

function attachReport() {
  const id = Number(lateReportId.value)
  if (!Number.isFinite(id)) {
    errorMessage.value = '请填写有效的观测记录ID'
    return
  }
  return run(() => attachJointReport(sheet.value!.id, id))
}

onMounted(reload)
</script>
