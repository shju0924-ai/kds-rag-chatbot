import { useEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { fetchConfig, streamChat } from './api'
import type { Config, Source, Turn } from './api'
import { Settings } from './components/Settings'
import { Sources } from './components/Sources'
import './App.css'

interface Message {
  id: number
  role: 'user' | 'assistant'
  content: string
  sources?: Source[]
  badCitations?: string[]
  notice?: string
  error?: string
  pending?: boolean
}

const EXAMPLES = [
  '고속철도 강화노반 두께 기준은?',
  '풍화암 깎기 비탈면 기울기는?',
  '터널 조명 설계 기준은?',
  '건널목은 몇 종으로 구분하나?',
]

let nextId = 1

export default function App() {
  const [config, setConfig] = useState<Config | null>(null)
  const [configError, setConfigError] = useState('')
  const [fields, setFields] = useState<string[]>([])
  const [topK, setTopK] = useState(8)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    fetchConfig()
      .then((c) => {
        setConfig(c)
        setTopK(c.top_k)
      })
      .catch((e: Error) => setConfigError(e.message))
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages])

  const update = (id: number, fn: (m: Message) => Message) =>
    setMessages((ms) => ms.map((m) => (m.id === id ? fn(m) : m)))

  async function send(question: string) {
    const query = question.trim()
    if (!query || busy || !config) return
    const history: Turn[] = messages
      .filter((m) => !m.error && m.content)
      .map((m) => ({ role: m.role, content: m.content }))
    // id는 상태 갱신 함수 밖에서 정한다 (StrictMode에서는 갱신 함수가 두 번 실행된다).
    const userId = nextId++
    const answerId = nextId++
    setMessages((ms) => [
      ...ms,
      { id: userId, role: 'user', content: query },
      { id: answerId, role: 'assistant', content: '', pending: true },
    ])
    setInput('')
    setBusy(true)
    const controller = new AbortController()
    abortRef.current = controller

    try {
      await streamChat(
        { query, history, fields, top_k: topK },
        (e) => {
          if (e.type === 'sources') update(answerId, (m) => ({ ...m, sources: e.sources }))
          else if (e.type === 'token') update(answerId, (m) => ({ ...m, content: m.content + e.text }))
          else if (e.type === 'reset') update(answerId, (m) => ({ ...m, content: '', notice: e.notice }))
          else if (e.type === 'done') update(answerId, (m) => ({ ...m, badCitations: e.bad_citations }))
          else if (e.type === 'error') update(answerId, (m) => ({ ...m, error: e.message }))
        },
        controller.signal,
      )
    } catch (err) {
      const aborted = (err as Error).name === 'AbortError'
      update(answerId, (m) => ({
        ...m,
        notice: aborted ? '답변 생성을 중단했습니다.' : m.notice,
        error: aborted ? m.error : (err as Error).message || '서버에 연결할 수 없습니다.',
      }))
    } finally {
      update(answerId, (m) => ({ ...m, pending: false }))
      setBusy(false)
      abortRef.current = null
    }
  }

  function reset() {
    abortRef.current?.abort()
    setMessages([])
  }

  if (configError) {
    return (
      <div className="fatal">
        <h1>백엔드에 연결할 수 없습니다</h1>
        <p>{configError}</p>
        <p>
          <code>backend</code> 폴더에서 <code>uvicorn main:app --port 8000</code> 을 실행했는지 확인하세요.
        </p>
      </div>
    )
  }

  return (
    <div className="layout">
      {config ? (
        <Settings
          config={config}
          fields={fields}
          setFields={setFields}
          topK={topK}
          setTopK={setTopK}
          onReset={reset}
        />
      ) : (
        <aside className="settings">불러오는 중…</aside>
      )}

      <main className="chat">
        <header>
          <h1>철도 설계기준 검색 챗봇</h1>
          <p>KDS 47 설계기준 원문에서 관련 조항을 찾아 근거와 함께 답합니다. 최종 확인은 반드시 원문으로 하세요.</p>
          {config && !config.llm_ready && (
            <p className="warning">
              RunPod 모델 서버가 설정되지 않아 답변을 만들 수 없습니다. 관련 조항 검색 결과만 표시됩니다.
              (<code>backend/.env</code> 의 <code>LLM_BASE_URL</code> 확인)
            </p>
          )}
        </header>

        <div className="messages" aria-live="polite">
          {messages.length === 0 && (
            <div className="empty">
              <p>예시 질문</p>
              <div className="examples">
                {EXAMPLES.map((q) => (
                  <button key={q} type="button" onClick={() => send(q)} disabled={!config}>
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <article key={m.id} className={`msg ${m.role}`}>
              {m.role === 'user' ? (
                <p>{m.content}</p>
              ) : (
                <>
                  {m.notice && <p className="notice">{m.notice}</p>}
                  {m.content ? (
                    <div className="markdown">
                      <Markdown remarkPlugins={[remarkGfm]}>{m.content}</Markdown>
                    </div>
                  ) : (
                    m.pending && !m.error && <p className="typing">조항을 찾고 답변을 쓰는 중…</p>
                  )}
                  {m.error && <p className="error">{m.error}</p>}
                  {m.badCitations && m.badCitations.length > 0 && (
                    <p className="warning">
                      검색된 조항에 없는 인용이 있습니다: {m.badCitations.join(', ')} — 원문으로 확인하세요.
                    </p>
                  )}
                  {m.sources && <Sources sources={m.sources} />}
                </>
              )}
            </article>
          ))}
          <div ref={bottomRef} />
        </div>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault()
            send(input)
          }}
        >
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                send(input)
              }
            }}
            placeholder="예) 고속철도 강화노반 두께 기준은?"
            rows={2}
            aria-label="질문 입력"
          />
          {busy ? (
            <button type="button" className="stop" onClick={() => abortRef.current?.abort()}>
              중단
            </button>
          ) : (
            <button type="submit" disabled={!input.trim() || !config}>
              질문
            </button>
          )}
        </form>
      </main>
    </div>
  )
}
