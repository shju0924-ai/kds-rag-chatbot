export interface Source {
  citation: string
  code: string
  title: string
  version: string | null
  field: string
  section: string
  section_title: string
  text: string
  score: number
}

export interface Config {
  fields: string[]
  top_k: number
  llm_ready: boolean
}

export interface Turn {
  role: 'user' | 'assistant'
  content: string
}

export type ChatEvent =
  | { type: 'sources'; sources: Source[] }
  | { type: 'token'; text: string }
  | { type: 'reset'; notice: string }
  | { type: 'done'; bad_citations: string[] }
  | { type: 'error'; message: string }

export interface ChatRequest {
  query: string
  history: Turn[]
  fields: string[]
  top_k: number
}

export async function fetchConfig(): Promise<Config> {
  const res = await fetch('/api/config')
  if (!res.ok) throw new Error(`설정을 불러오지 못했습니다 (${res.status})`)
  return res.json()
}

/** /api/chat 의 SSE 스트림을 읽어 이벤트마다 onEvent 를 호출한다. */
export async function streamChat(
  req: ChatRequest,
  onEvent: (e: ChatEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
    signal,
  })
  if (!res.ok || !res.body) {
    throw new Error(`서버 오류 (${res.status})`)
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += value
    const frames = buf.split('\n\n')
    buf = frames.pop() ?? ''
    for (const frame of frames) {
      const line = frame.split('\n').find((l) => l.startsWith('data: '))
      if (line) onEvent(JSON.parse(line.slice(6)) as ChatEvent)
    }
  }
}
