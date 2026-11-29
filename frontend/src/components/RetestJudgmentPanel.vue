<template>
  <div class="modal-backdrop" data-testid="retest-detail">
    <section class="modal retest-modal">
      <header class="page-head">
        <div>
          <h3>{{ title }}</h3>
          <p class="page-desc">{{ subtitle }}</p>
        </div>
        <button class="btn ghost" type="button" data-testid="close-retest" @click="$emit('close')">
          关闭
        </button>
      </header>

      <p v-if="loading" class="empty-state">复测判定读取中…</p>
      <p v-else-if="error" class="error-text">{{ error }}</p>

      <template v-else-if="judgment">
        <div class="stat-row">
          <article class="stat-card">
            <span class="stat-label">综合判定</span>
            <strong class="stat-value" :class="verdictClass" data-testid="judgment-verdict">
              {{ judgment.综合判定 }}
            </strong>
          </article>
          <article class="stat-card">
            <span class="stat-label">生态评分</span>
            <strong class="stat-value" data-testid="judgment-score">
              {{ judgment.生态评分 ?? '—' }}
            </strong>
          </article>
          <article class="stat-card">
            <span class="stat-label">采用样本修订</span>
            <strong class="stat-value">{{ judgment.样本修订 ?? '—' }}</strong>
          </article>
        </div>

        <table class="data-table" data-testid="judgment-items">
          <thead>
            <tr>
              <th>必测指标</th><th>原样本值</th><th>补正值</th><th>实际使用值</th>
              <th>本项下限</th><th>单项结论</th><th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in judgment.单项判定" :key="item.指标" :data-testid="`judgment-item-${item.指标}`">
              <td>{{ item.指标 }}</td>
              <td>{{ item.原样本值 ?? '—' }}</td>
              <td>{{ item.补正值 ?? '—' }}</td>
              <td>{{ item.实际使用值 ?? '—' }}</td>
              <td>{{ item.本项下限 }}</td>
              <td>
                <span :class="item.达标 ? 'tag-pass' : 'tag-fail'">
                  {{ item.缺项 ? '缺证' : item.达标 ? '达标' : '不达标' }}
                </span>
              </td>
              <td>{{ item.待补原因 || item.不达标原因 || '—' }}</td>
            </tr>
          </tbody>
        </table>

        <div v-if="judgment.待补原因?.length" class="notice warn" data-testid="missing-evidence">
          待补原因：{{ judgment.待补原因.join('；') }}
        </div>

        <div v-if="judgment.未达标原因?.length" class="notice warn" data-testid="failed-indicators">
          未达标：{{ judgment.未达标原因.join('；') }}
        </div>

        <div v-if="needEvidence" class="notice warn" data-testid="evidence-gap">
          缺证据：{{ evidenceGap }}
        </div>

        <div v-if="judgment.实验室回执" class="notice" data-testid="lab-receipt">
          实验室回执：{{ judgment.实验室回执.实验室回执编号 || '暂无编号' }}，
          由{{ judgment.实验室回执.接收角色 }}（{{ judgment.实验室回执.接收人 }}）接收
        </div>

        <p v-if="judgment.签发快照" class="page-desc" data-testid="signoff-snapshot">
          签发快照：{{ judgment.签发时间 }}，采用修订 {{ judgment.签发时修订 }}。
          {{ judgment.回查说明 }}
        </p>

        <div v-if="judgment.待办?.length" class="notice warn" data-testid="project-todos">
          复测待办：
          <span v-for="todo in judgment.待办" :key="todo.原因">
            {{ todo.类型 }}（{{ todo.原因 }}）
          </span>
        </div>
      </template>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { getCheckJudgment, getCompletionJudgment } from '@/api/backend-service'
import type { RetestJudgment } from '@/data/types'

const props = defineProps<{
  moduleKey: string
  id: number
  title: string
  subtitle: string
}>()
defineEmits<{ close: [] }>()

const judgment = ref<RetestJudgment | null>(null)
const loading = ref(false)
const error = ref('')

const verdictClass = computed(() => {
  if (!judgment.value) return ''
  if (judgment.value.综合判定 === '达标') return 'tag-pass'
  if (judgment.value.综合判定 === '不达标') return 'tag-fail'
  return 'tag-warn'
})

const needEvidence = computed(() =>
  Boolean(judgment.value?.单项判定?.some((item) => item.缺项)),
)

const evidenceGap = computed(() =>
  (judgment.value?.单项判定 || [])
    .filter((item) => item.缺项)
    .map((item) => item.待补原因 || `缺少${item.指标}复测证据`)
    .join('；'),
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    judgment.value = props.moduleKey === 'eco_restore'
      ? await getCompletionJudgment(props.id)
      : await getCheckJudgment(props.id)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '复测判定读取失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => props.id, load)
</script>
