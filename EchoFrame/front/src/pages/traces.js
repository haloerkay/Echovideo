import cases from './cases.json'
import spans from './spans.json'

// Attach only the two publicly reviewed texts to their matching delivery stages.
export const recordings = Object.entries(cases).map(([key, item]) => ({
  title: item.title,
  demo: true,
  spans: spans[key].map(span => ({
    ...span,
    traceId: item.traceId,
    ...(span.name === 'receive_query' ? { input: { message: item.question } } : {}),
    ...(span.name === 'agent.deliver' || span.name === 'finish' ? { output: { text: item.answer } } : {}),
  })),
}))
