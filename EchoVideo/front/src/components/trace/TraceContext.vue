<script setup>
/* global defineProps */
import { computed } from 'vue'
import TraceDonut from './TraceDonut.vue'
const props = defineProps({ selection: { type: Object, required: true }, showEmpty:Boolean, aggregate:Boolean, windowUsage:{type:Object,default:()=>({used:null,capacity:null})} })
const colors = {
  system_prompt:'var(--trace-clay)', tool_catalog:'var(--trace-charcoal)',
  skill_catalog:'var(--trace-skill)', agent_catalog:'var(--trace-agent)',
  execution_context:'var(--trace-execution)', focus:'var(--trace-sage)',
  memory_context:'var(--trace-memory)', environment_context:'var(--trace-environment)',
  reference_context:'var(--trace-reference)', current_context:'var(--trace-current)',
  runtime_state:'var(--trace-runtime)', output_contract:'var(--trace-output)',
  'context.system_bytes':'var(--trace-clay)', 'context.user_bytes':'var(--trace-sage)',
  'context.assistant_bytes':'var(--trace-charcoal)', 'context.tool_result_bytes':'var(--trace-current)',
  'context.tools_bytes':'var(--trace-environment)',
}
const total = computed(() => props.selection.slots.reduce((sum, slot) => sum + (Number.isFinite(slot.bytes) && slot.bytes >= 0 ? slot.bytes : 0), 0))
const complete = computed(() => props.selection.slots.every(slot => Number.isFinite(slot.bytes) && slot.bytes >= 0))
const slots = computed(() => {
  const rows = props.selection.slots.map(slot => ({...slot,color:colors[slot.name] || 'var(--trace-sand)',value:slot.bytes}))
  const {used,unit} = props.windowUsage
  const overhead = unit === 'B' && complete.value && used != null ? Math.max(0,used-total.value) : 0
  if (overhead > 0) rows.push({name:'request_overhead',label:'请求开销',bytes:overhead,value:overhead,color:'var(--trace-sand)'})
  const denominator = total.value+overhead
  return rows.map(slot => ({...slot,share:complete.value && denominator > 0 ? slot.bytes/denominator*100 : null}))
})
const compact = value => value == null ? '—' : value >= 1000000 ? `${(value/1000000).toFixed(2).replace(/\.?0+$/, '')}M` : value >= 1000 ? `${(value/1000).toFixed(1).replace(/\.0$/, '')}k` : String(value)
const windowSegments = computed(() => {
  const {used,capacity} = props.windowUsage
  if (used == null || capacity == null) return [{value:1,color:'var(--workbench-border)'}]
  const ratio = Math.min(1,Math.max(0,used/capacity))
  const occupied = ratio === 0 ? 0 : ratio === 1 ? capacity : capacity*ratio
  const visible = slots.value.filter(slot => Number.isFinite(slot.bytes) && slot.bytes > 0)
  const weight = visible.reduce((sum,slot) => sum+slot.bytes,0)
  const segments = weight > 0 ? visible.map(slot => ({label:slot.label,color:slot.color,value:(slot.bytes/weight)*occupied})) : [{label:'已用',value:occupied,color:'var(--trace-clay)'}]
  return [...segments,{label:'剩余',value:Math.max(0,capacity-occupied),color:'var(--workbench-border)'}]
})
const bytes = value => value == null ? '未记录' : `${new Intl.NumberFormat('zh-CN').format(value)} B`
</script>

<template>
  <section v-if="selection.visible || showEmpty" class="context-section" aria-label="上下文模块装配">
    <header><h3>上下文构成</h3></header>
    <TraceDonut :segments="windowSegments" :value="windowUsage.used == null ? '—' : windowUsage.unit === 'B' ? (windowUsage.used/1024).toFixed(1) : compact(windowUsage.used)" :unit="windowUsage.unit === 'B' ? 'KiB' : 'Token'" :caption="windowUsage.capacity == null ? '' : `/ ${windowUsage.unit === 'B' ? `${(windowUsage.capacity/1024).toFixed(0)} KiB` : compact(windowUsage.capacity)}`" :label="`上下文构成示意；已用 ${windowUsage.used == null ? '—' : windowUsage.used} ${windowUsage.unit || 'Token'}，上下文容量 ${windowUsage.capacity == null ? '—' : windowUsage.capacity} ${windowUsage.unit || 'Token'}`" />
    <p class="window-label" :title="windowUsage.capacity == null ? '' : `${new Intl.NumberFormat('zh-CN').format(windowUsage.capacity)} ${windowUsage.unit || 'Token'}`">{{ windowUsage.unit === 'B' ? '已用 / 输入预算' : '已用 / 上下文窗口' }}</p>
    <dl class="context-slots">
      <div v-for="slot in slots" :key="slot.name">
        <dt><i :style="{ background: slot.color }" aria-hidden="true"></i>{{ slot.label }}</dt>
        <dd>{{ bytes(slot.bytes) }}<span v-if="slot.share != null">{{ slot.share.toFixed(1) }}%</span></dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.context-section{display:flex;flex-direction:column;margin:0;padding:16px;border:1px solid var(--workbench-border);border-radius:9px;background:var(--trace-card,var(--workbench-raised));color:var(--workbench-ink);font-size:12px;min-width:0;}
.window-label{text-align:center;color:var(--workbench-muted);font-size:var(--trace-caption,12px);margin:-8px 0 16px;}
.context-empty{margin:24px 0;color:var(--workbench-muted);font-size:12px;}
.context-count{margin:6px 0 0;color:var(--workbench-muted);font-size:var(--trace-caption,12px);}
header{display:flex;align-items:center;justify-content:space-between;gap:8px;}h3{margin:0;font-size:13px;font-weight:600;}header>span{font-size:var(--trace-caption,12px);color:var(--workbench-muted);white-space:nowrap;}
.context-slots{display:flex;flex:1;flex-direction:column;margin:0;}.context-slots>div{display:flex;flex:1;justify-content:space-between;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--workbench-border-subtle);}
dt{min-width:0;overflow-wrap:anywhere;}.context-slots dt{display:flex;align-items:center;gap:6px;font-size:var(--trace-caption,12px);}.context-slots i{width:7px;height:7px;border-radius:2px;flex-shrink:0;}
dd{margin:0;font-size:var(--trace-caption,12px);font-variant-numeric:tabular-nums;}.context-slots dd{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:2px 8px;white-space:nowrap;}.context-slots dd span{width:39px;text-align:right;color:var(--workbench-muted);}
.context-protocol{margin-top:12px;font-size:var(--trace-caption,12px);color:var(--workbench-muted);}summary{cursor:pointer;}summary:focus-visible{outline:2px solid var(--workbench-focus);outline-offset:3px;}.context-protocol dl{margin:8px 0 0;}.context-protocol dl>div{display:grid;grid-template-columns:64px minmax(0,1fr);gap:8px;padding:4px 0;}.context-protocol dd{overflow-wrap:anywhere;}
</style>
