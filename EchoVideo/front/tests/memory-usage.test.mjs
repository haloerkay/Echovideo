import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { nextTick, ref } from 'vue'

const source = readFileSync(new URL('../src/components/agent/MemoryUsage.vue', import.meta.url), 'utf8')
const script = source.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
const make = new Function('ref', 'nextTick', 'useUserStore', 'defineProps', 'onMemoryChanged',
  'memoryRequest', 'watch', 'onBeforeUnmount', script + '\nreturn {items, jobs, retry, retrying, decisions}')
function mount(request) {
  let changed, reload
  const user = { user: { token: 'demo' } }
  const component = make(ref, nextTick, () => user, () => ({ runId:'run' }),
    listener => { changed = listener }, request, (_, cb) => { reload = cb }, () => {})
  return { ...component, user, reload, changed }
}

test('save-only answers expose their own job and retry with its ID', async () => {
  const job = { job_id:'abc', run_id:'run', state:'DEAD' }
  const calls = []
  const vm = mount(async (path, options) => {
    calls.push([path, options])
    if (path.endsWith('/memory')) return { items:[], jobs:[job] }
    if (path.endsWith('/retry')) return {}
    return [{ ...job, state:'SUCCEEDED', decision_counts:{ ADD:1 } }]
  })
  await vm.changed()
  assert.equal(vm.items.value.length, 0)
  assert.equal(vm.jobs.value[0].state, 'DEAD')
  assert.match(source, /v-if="items.length \|\| jobs.length"/)
  await vm.retry(job)
  assert.equal(calls[1][0], '/runs/run/memory-jobs/abc/retry')
  assert.equal(calls[1][1].method, 'POST')
  assert.ok(calls[1][1].headers['Idempotency-Key'])
  assert.equal(vm.jobs.value[0].state, 'SUCCEEDED')
  assert.match(vm.decisions(vm.jobs.value[0].decision_counts), /^新增 1/)
  assert.equal(vm.retrying.value, null)
})

test('old reference-only results work, and stale writes cannot repopulate a logged-out view', async () => {
  let finish
  const vm = mount(async () => new Promise(resolve => { finish = resolve }))
  const first = vm.changed()
  finish({ items:[{id:'mine'}] })
  await first
  assert.equal(vm.items.value[0].id, 'mine')
  assert.equal(vm.jobs.value.length, 0)
  const delayed = vm.changed()
  vm.user.user.token = null
  vm.reload()
  finish({ items:[{id:'old'}], jobs:[{job_id:'old'}] })
  await delayed
  assert.equal(vm.items.value.length + vm.jobs.value.length, 0)
})
