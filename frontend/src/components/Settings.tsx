import type { Config } from '../api'

interface Props {
  config: Config
  fields: string[]
  setFields: (f: string[]) => void
  topK: number
  setTopK: (k: number) => void
  onReset: () => void
}

export function Settings(p: Props) {
  const toggleField = (f: string) =>
    p.setFields(p.fields.includes(f) ? p.fields.filter((x) => x !== f) : [...p.fields, f])

  return (
    <aside className="settings">
      <section>
        <h2>분야 필터</h2>
        <div className="chips">
          {p.config.fields.map((f) => (
            <button
              key={f}
              type="button"
              className={`chip ${p.fields.includes(f) ? 'on' : ''}`}
              aria-pressed={p.fields.includes(f)}
              onClick={() => toggleField(f)}
            >
              {f}
            </button>
          ))}
        </div>
        <p className="hint">{p.fields.length === 0 ? '전체 분야에서 검색' : `${p.fields.length}개 분야만 검색`}</p>
      </section>

      <section>
        <h2>
          검색할 조항 수 <output>{p.topK}</output>
        </h2>
        <input
          type="range"
          min={3}
          max={15}
          value={p.topK}
          onChange={(e) => p.setTopK(Number(e.target.value))}
          aria-label="검색할 조항 수"
        />
      </section>

      <button type="button" className="reset" onClick={p.onReset}>
        대화 초기화
      </button>
    </aside>
  )
}
