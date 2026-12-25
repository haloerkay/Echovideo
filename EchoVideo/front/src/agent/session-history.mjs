import {
  extractVideoPicker,
  isVideoPickerClarification,
  parseVideoSelectionReply,
} from './video-picker.mjs'

export function mergeMessages(existing, incoming) {
  const messages = new Map(existing.map(message => [message.id, message]))
  for (const message of incoming) {
    const role = message?.role === 'USER' ? 'user' : message?.role === 'ASSISTANT' ? 'assistant' : message?.role
    if (!message || typeof message.id !== 'string' || typeof message.runId !== 'string' || !Number.isSafeInteger(message.sequence) || !['user', 'assistant'].includes(role) || typeof message.text !== 'string') throw new Error('会话历史格式不正确')
    messages.set(message.id, { ...message, role })
  }
  return [...messages.values()].sort((a, b) => a.sequence - b.sequence)
}
export function historicalTurns(messages, liveTurns) {
  const live = new Set()
  for (const turn of liveTurns || []) {
    if (turn?.runId) live.add(turn.runId)
    for (const mergedId of turn?.mergedRunIds || []) live.add(mergedId)
  }
  const firstLive = messages.find(message => live.has(message.runId))?.sequence ?? Infinity
  const turns = new Map()
  for (const message of messages) {
    if (live.has(message.runId) || message.sequence >= firstLive) continue
    let turn = turns.get(message.runId)
    if (!turn) {
      turn = {runId: message.runId, message: '', events: [], historical: true, snapshot: {runId: message.runId, status: 'SUCCEEDED', createdAt: message.at}}
      turns.set(message.runId, turn)
    }
    if (message.traceId) turn.snapshot.traceId = message.traceId
    if (message.role === 'user') turn.message = message.text
    else turn.snapshot.answer = {text: message.text}
  }
  return [...turns.values()]
}

function activeClarificationText(turn) {
  if (turn?.selectedVideo || (turn?.mergedRunIds?.length || 0) > 0) return ''
  if (turn?.historical) return turn?.snapshot?.answer?.text || ''
  return turn?.snapshot?.status === 'NEEDS_INPUT' ? (turn?.snapshot?.clarification || '') : ''
}

function strictReplyVideoId(turn, historyMessages) {
  if ((turn?.mergedRunIds?.length || 0) > 0) return null
  const fromMessage = parseVideoSelectionReply(turn?.message)
  if (fromMessage) return fromMessage
  if (Array.isArray(historyMessages)) {
    const userMsg = historyMessages.find(m => m.runId === turn?.runId && m.role === 'user')
    const fromHistory = parseVideoSelectionReply(userMsg?.text)
    if (fromHistory) return fromHistory
  }
  return null
}

function resolveCandidateTitle(videoId, prevText, saved) {
  if (saved?.title) return saved.title
  const parsed = extractVideoPicker({ status: 'NEEDS_INPUT', clarification: prevText })
  const found = parsed.candidates.find(c => c.videoId === String(videoId))
  return found?.title || `视频${videoId}`
}

export function foldConversationTurns(turns, historyMessages = [], savedSelections = {}) {
  if (!Array.isArray(turns) || !turns.length) return []
  const result = []
  for (const current of turns) {
    const prev = result[result.length - 1]
    if (prev && !prev.command && current && !current.command) {
      const prevText = activeClarificationText(prev)
      const pickedVideoId = isVideoPickerClarification(prevText)
        ? strictReplyVideoId(current, historyMessages)
        : null
      if (pickedVideoId) {
        const mergedIds = Array.from(new Set([...(prev.mergedRunIds || []), prev.runId, ...(current.mergedRunIds || [])].filter(Boolean)))
        const selectedVideo = current.selectedVideo || {
          videoId: pickedVideoId,
          title: resolveCandidateTitle(pickedVideoId, prevText, savedSelections?.[current.runId]),
        }
        result[result.length - 1] = {
          ...current,
          message: prev.message || current.message,
          foldedClarification: prevText,
          selectedVideo,
          mergedRunIds: mergedIds,
        }
        continue
      }
    }
    const ownSaved = current?.runId && savedSelections?.[current.runId]
    if (ownSaved && !current.selectedVideo && !current.command) {
      result.push({
        ...current,
        selectedVideo: {
          videoId: String(ownSaved.videoId),
          title: ownSaved.title || `视频${ownSaved.videoId}`,
        },
      })
      continue
    }
    result.push(current)
  }
  return result
}
