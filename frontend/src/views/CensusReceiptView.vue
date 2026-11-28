<template>
  <section class="page" data-module="census_receipt">
    <header class="page-head">
      <div>
        <h2>普查同步与登记回执</h2>
        <p class="page-desc">
          只有「已确认」普查可提交种群更新；确认零与缺失值严格区分，同日重叠区域不叠加，
          冲突范围撤下转复核并由登记组回写，待核普查走补调查入口。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="reload" @click="reload">刷新台账</button>
      </div>
    </header>

    <p v-if="message" class="page-desc" :class="messageOk ? 'ok-text' : 'error-text'" data-testid="message">
      {{ message }}
    </p>

    <h3 class="section-title">普查记录（同步入口）</h3>
    <table class="data-table" data-testid="census-table">
      <thead>
        <tr>
          <th>ID</th><th>普查区域</th><th>目标物种</th><th>目击数量</th>
          <th>普查日期</th><th>状态</th><th>待核原因 / 回执</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in censusRows" :key="String(row.id)" :data-status="String(row.status)">
          <td>{{ row.id }}</td>
          <td>{{ row['普查区域'] }}</td>
          <td>{{ row['目标物种'] }}</td>
          <td>{{ formatCount(row['目击数量']) }}</td>
          <td>{{ row['普查日期'] }}</td>
          <td>{{ row.status }}</td>
          <td>{{ row['待核原因'] || row['回执编号'] || '—' }}</td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`sync-${row.id}`"
              @click="submitSync(Number(row.id))"
            >
              提交种群更新
            </button>
            <button
              v-if="row.status === '需重查'"
              class="link"
              type="button"
              :data-testid="`resurvey-${row.id}`"
              @click="openResurvey(Number(row.id))"
            >
              补调查
            </button>
          </td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">登记公布台账（按实际采用范围出具回执）</h3>
    <table class="data-table" data-testid="ledger-table">
      <thead>
        <tr>
          <th>回执编号</th><th>普查#</th><th>物种</th><th>日期</th><th>数量结果</th>
          <th>确认零</th><th>采用范围</th><th>撤下转复核范围</th><th>结果</th><th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in ledger" :key="item.receipt_no" :data-testid="`ledger-${item.receipt_no}`">
          <td>{{ item.receipt_no }}</td>
          <td>{{ item.census_id }}</td>
          <td>{{ item.species_name }}</td>
          <td>{{ item.census_date }}</td>
          <td>{{ item.count_result }}</td>
          <td>{{ item.zero_confirmed ? '是' : '否' }}</td>
          <td>{{ formatScopes(item.adopted_scopes) }}</td>
          <td>{{ formatScopes(item.withdrawn_scopes) || '—' }}</td>
          <td>{{ item.result }}</td>
          <td>{{ item.status }}</td>
        </tr>
        <tr v-if="!ledger.length">
          <td colspan="10" class="empty-state">暂无公布回执</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">普查复核清单（登记组回写）</h3>
    <table class="data-table" data-testid="review-table">
      <thead>
        <tr>
          <th>ID</th><th>类型</th><th>关联回执</th><th>普查#</th><th>物种</th>
          <th>采用范围</th><th>撤下范围</th><th>状态</th><th>原因</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="todo in reviews" :key="String(todo.id)" :data-testid="`review-${todo.id}`">
          <td>{{ todo.id }}</td>
          <td>{{ todo['类型'] }}</td>
          <td>{{ todo.receipt_no || '—' }}</td>
          <td>{{ todo.census_id }}</td>
          <td>{{ todo.species_name }}</td>
          <td>{{ formatScopes(todo.adopted_scopes) || '—' }}</td>
          <td>{{ formatScopes(todo.withdrawn_scopes) || '—' }}</td>
          <td>{{ todo.status }}</td>
          <td>{{ todo.reason }}</td>
          <td class="row-actions">
            <template v-if="todo.status === '待复核'">
              <button class="link" type="button" :data-testid="`approve-${todo.id}`" @click="writeback(todo.id, '复核通过')">
                复核通过
              </button>
              <button class="link" type="button" :data-testid="`reject-${todo.id}`" @click="writeback(todo.id, '复核驳回')">
                复核驳回
              </button>
            </template>
            <span v-else class="page-desc">{{ todo.note || '已办结' }}</span>
          </td>
        </tr>
        <tr v-if="!reviews.length">
          <td colspan="10" class="empty-state">暂无复核待办或补调查入口</td>
        </tr>
      </tbody>
    </table>

    <div v-if="resurveyOpen" class="modal-backdrop" data-testid="resurvey-modal">
      <form class="modal" @submit.prevent="confirmResurvey">
        <h3>补调查入口（普查 #{{ resurveyCensusId }}）</h3>
        <label class="create-field">
          <span>待核 / 补调查原因</span>
          <input v-model="resurveyReason" data-testid="resurvey-reason" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="resurveyOpen = false">取消</button>
          <button class="btn primary" type="submit" data-testid="resurvey-submit">生成补调查入口</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  listEntries,
  loadCensusReviews,
  loadPublicationLedger,
  requestCensusResurvey,
  submitCensusUpdate,
  writebackCensusReview,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import type { CensusReview as ReviewRow, PublicationEntry as LedgerRow } from '@/api/backend-service'

const censusRows = ref<EntryRow[]>([])
const ledger = ref<LedgerRow[]>([])
const reviews = ref<ReviewRow[]>([])
const message = ref('')
const messageOk = ref(true)
const resurveyOpen = ref(false)
const resurveyCensusId = ref(0)
const resurveyReason = ref('')

function formatScopes(scopes: Record<string, number> | undefined): string {
  if (!scopes) return ''
  return Object.entries(scopes).map(([region, count]) => `${region}:${count}`).join('、')
}

function formatCount(value: unknown): string {
  // 缺失值（空串/null）明确展示为「缺失（不可当零）」，与确认零 0 区分。
  if (value === null || value === undefined || String(value).trim() === '') {
    return '缺失（不可当零）'
  }
  return String(value)
}

function flash(text: string, ok = true) {
  message.value = text
  messageOk.value = ok
}

async function reload() {
  try {
    const [censusPage, ledgerPage, reviewPage] = await Promise.all([
      listEntries('population_census', {}),
      loadPublicationLedger(),
      loadCensusReviews(),
    ])
    censusRows.value = censusPage.items
    ledger.value = ledgerPage.items
    reviews.value = reviewPage.items
  } catch (error) {
    flash(error instanceof Error ? error.message : '台账读取失败', false)
  }
}

async function submitSync(censusId: number) {
  const { ok, payload } = await submitCensusUpdate(censusId)
  if (!ok) {
    // 未确认 / 缺失值 / 跨区同名：入口给出真正确认的拒绝原因，档案不被改动。
    flash(`普查 #${censusId} 同步被拒绝：${payload?.detail ?? '未知原因'}`, false)
  } else {
    const withdrawn = formatScopes(payload.withdrawn_scopes)
    flash(
      `回执 ${payload.receipt_no}：${payload.result}；采用范围 ${formatScopes(payload.adopted_scopes)}`
      + (withdrawn ? `；撤下转复核范围 ${withdrawn}` : '')
      + (payload.zero_confirmed ? '（含真正确认零值）' : ''),
      true,
    )
  }
  await reload()
}

function openResurvey(censusId: number) {
  resurveyCensusId.value = censusId
  resurveyReason.value = ''
  resurveyOpen.value = true
}

async function confirmResurvey() {
  const { ok, payload } = await requestCensusResurvey(resurveyCensusId.value, resurveyReason.value)
  resurveyOpen.value = false
  if (ok) {
    flash(`普查 #${resurveyCensusId.value} 已生成补调查入口（票据 ${payload.ticket_id}）`, true)
  } else {
    flash(payload?.detail ?? '补调查入口生成失败', false)
  }
  await reload()
}

async function writeback(todoId: number, result: string) {
  const { ok, payload } = await writebackCensusReview(todoId, result, result === '复核通过' ? '采纳补报结果' : '冲突未解除，需补调查')
  if (ok) {
    flash(`复核待办 ${todoId} 已回写：${result}`, true)
  } else {
    flash(payload?.detail ?? '复核回写失败', false)
  }
  await reload()
}

onMounted(reload)
</script>

<style scoped>
.section-title { font-size: 15px; margin: 18px 0 8px; }
.ok-text { color: #067647; }
</style>
