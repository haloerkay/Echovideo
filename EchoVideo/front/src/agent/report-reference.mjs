import { reportPath, validRunId } from './protocol.mjs'

// A signed 64-bit ID can round to its neighbour before a reviver runs.
// Without the original decimal token, the numeric value must remain ineligible.
export function parseReportReceipt(text) {
  return JSON.parse(text, (_, value, context) =>
    typeof value === 'number' && !Number.isSafeInteger(value) &&
    /^[1-9]\d{15,18}$/.test(context?.source) ? context.source : value)
}

function videoId(value) {
  if (Number.isSafeInteger(value) && value > 0) return String(value)
  return typeof value === 'string' && /^[1-9]\d{0,18}$/.test(value) &&
    (value.length < 19 || value <= '9223372036854775807') ? value : null
}

// A report with no topics is delivered under a different, server-issued title.
export function feedbackReportLabel(topics) {
  if (!Array.isArray(topics)) return null
  return topics.length ? '观众反馈报告' : '观众反馈简报'
}

// Only an admitted lookup receipt can lead from one run to another. The answer,
// session history and model-authored links are never sources of identifiers.
export function mayReferenceReport(snapshot) {
  const ids = snapshot?.answer?.evidenceIds
  return snapshot?.status === 'SUCCEEDED' && validRunId(snapshot.runId) && validRunId(snapshot.sessionId)
    && !snapshot.task && Array.isArray(ids) && ids.length === 1 && typeof ids[0] === 'string' && /^ev_[0-9a-f]{32}$/.test(ids[0])
}

function sameScope(item, owner, video, readable) {
  const videos = readable ? item?.owner?.readableVideoIds : item?.owner?.videoIds
  return !!owner?.tenantId && !!owner?.userId && owner.tenantId === item?.owner?.tenantId &&
    owner.userId === item.owner.userId && Array.isArray(videos) && videos.length === 1 && videoId(videos[0]) === video
}

function sameRequest(data, original, isVideo) {
  const request = data.request
  if (isVideo) {
    const clip = original.videoContent
    return videoId(clip?.videoId) === videoId(request.videoId) && !!data.sourceVersion && clip.sourceVersion === data.sourceVersion &&
      Number.isSafeInteger(request.startMs) && Number.isSafeInteger(request.endMs) &&
      request.startMs >= 0 && request.endMs > request.startMs &&
      clip.startMs === request.startMs && clip.endMs === request.endMs
  }
  const facts = original.feedback
  const range = facts?.request
  return videoId(range?.videoId) === videoId(request.videoId) && facts.artifactId === data.artifact_id &&
    facts.jobId === data.source_run_id && !!request.start && !!request.end &&
    range.start === request.start && range.end === request.end &&
    Array.isArray(range.sources) && Array.isArray(request.sources) && request.sources.length > 0 &&
    range.sources.length === request.sources.length &&
    request.sources.every((name, i) => ['COMMENT', 'DANMAKU'].includes(name) && range.sources[i] === name)
}

export async function resolveReportReference(snapshot, read, currentPath) {
  if (currentPath) {
    const runId = snapshot.runId
    const ids = snapshot.answer?.evidenceIds
    if (snapshot.status !== 'SUCCEEDED' || !reportPath(runId, currentPath) ||
        !Array.isArray(ids) || ids.length !== 1 || !/^fb_[0-9a-f]{32}$/.test(ids[0])) return null
    const receipt = await read(runId, '/evidence/' + ids[0])
    const feedback = receipt?.feedback
    if (receipt?.id !== ids[0] || receipt.runId !== runId || feedback?.jobId !== runId ||
        feedback.url !== currentPath || currentPath !== `/api/agent/runs/${runId}/reports/${feedback.artifactId}`) return null
    const label = feedbackReportLabel(feedback.topics)
    return label ? { runId, path: currentPath, label } : null
  }
  if (!mayReferenceReport(snapshot)) return null
  const [id] = snapshot.answer.evidenceIds
  const receipt = await read(snapshot.runId, '/evidence/' + id)
  const lookup = receipt?.lookup
  const data = lookup?.data
  if (receipt?.id !== id || receipt.runId !== snapshot.runId ||
      lookup?.kind !== 'resource-lookup-v1' || lookup.operation !== 'read_report' ||
      data?.historical !== true || data.freshness !== 'SOURCE_SNAPSHOT_ONLY') return null

  const { source_run_id: runId, source_evidence_id: evidenceId, artifact_id: artifact } = data
  const video = videoId(data.request?.videoId)
  const isVideo = data.sourceVersion != null
  if (!validRunId(runId) || runId === snapshot.runId || typeof evidenceId !== 'string' ||
      !/^[\w-]{1,128}$/.test(evidenceId) || typeof artifact !== 'string' ||
      !artifact.startsWith('rp_') || !validRunId(artifact.slice(3)) ||
      !video || !Array.isArray(lookup.videoIds) ||
      lookup.videoIds.length !== 1 || videoId(lookup.videoIds[0]) !== video ||
      !sameScope(receipt, receipt.owner, video, isVideo) ||
      (isVideo ? data.section != null : data.section !== 'summary')) return null
  const path = reportPath(runId, `/api/agent/runs/${runId}/reports/${artifact}`)
  if (!path || (data.url != null && data.url !== path)) return null

  const source = await read(runId, '')
  if (source?.runId !== runId || source.sessionId !== snapshot.sessionId || source.status !== 'SUCCEEDED' ||
      !Array.isArray(source.answer?.evidenceIds) || !source.answer.evidenceIds.includes(evidenceId)) return null
  const list = await read(runId, '/artifacts')
  if (!Array.isArray(list)) return null
  const items = list.filter(item => item?.id === artifact)
  if (items.length !== 1 || items[0].mediaType !== 'text/html' || items[0].evidenceId !== evidenceId) return null
  const original = await read(runId, '/evidence/' + evidenceId)
  if (original?.id !== evidenceId || original.runId !== runId ||
      !sameScope(original, receipt.owner, video, isVideo) || !sameRequest(data, original, isVideo)) return null
  const label = isVideo ? '视频内容报告' : feedbackReportLabel(original.feedback.topics)
  if (!label || items[0].name !== label) return null
  return { runId, path, label }
}
