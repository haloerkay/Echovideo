// Only recorded questions are replayed. Follow-ups are scoped to the preceding example.
export const starters = ['M1', 'Z1', 'K1', 'X4']
const next = {
  M1: ['M2', 'D1', 'D2'], M2: ['D1', 'D2'], D1: ['D2', 'M1'], D2: ['M1'],
  K1: ['K2', 'K3'], K2: ['K3'], K3: ['K4'], X4: ['X5'], X5: ['X6'],
}
const labels = {
  M1: '查询视频弹幕', M2: '复述上轮结果', D1: '那前天呢？', D2: '那今天呢？',
  Z1: '对比浅景深和深景深', K1: '什么是长镜头？', K2: '再说得通俗一点', K3: '聊聊蒙太奇',
  K4: '再举个例子', X4: '记住一个片名', X5: '更正片名', X6: '复述新片名', L1: '查找历史视频',
}
export function choices(previous, cases) {
  const ids = previous ? [...new Set([...(next[previous] || []), 'L1', ...starters])].filter(key => key !== previous).slice(0, 4) : starters
  return ids.map(key => ({
    title: labels[key], text: cases[key].question, icon: { M1:'list', Z1:'stage', K1:'question', X4:'layers' }[key] || 'arrow',
  }))
}
export function matchCase(message, previous, cases) {
  const text = message.trim().replace(/[。？?！!]+$/, '')
  if (!text) return
  const normalize = value => value.replace(/[。？?！!]+$/, '')
  const exact = Object.keys(cases).find(key => [labels[key], cases[key].question].some(s => s && normalize(s) === text))
  if (exact === 'M2' && !previous) return 'N1'
  if (exact && ([...starters, 'L1', 'K3'].includes(exact) || next[previous]?.includes(exact))) return exact
  if (/^(查一下|查询)?(视频\s*1001的?)?(昨天的?)?弹幕(数|数量|有多少条?)?$/.test(text)) return 'M1'
  if (/^(什么是)?蒙太奇$/.test(text)) return 'K3'
  if (/^长镜头(是什么)?$/.test(text)) return 'K1'
  if (/^(对比)?(浅景深和深景深|景深对比)$/.test(text)) return 'Z1'
}
