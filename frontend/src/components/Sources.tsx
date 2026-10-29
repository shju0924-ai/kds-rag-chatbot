import { useState } from 'react'
import type { Source } from '../api'

export function Sources({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState<number | null>(null)
  if (sources.length === 0) return null

  return (
    <details className="sources">
      <summary>참고한 조항 {sources.length}개</summary>
      <ol>
        {sources.map((s, i) => (
          <li key={`${s.citation}-${i}`}>
            <button
              type="button"
              className="source-head"
              aria-expanded={open === i}
              onClick={() => setOpen(open === i ? null : i)}
            >
              <span className="cite">{s.citation}</span>
              <span className="source-title">
                {s.title} — {s.section_title}
              </span>
              <span className="meta">
                {s.field} · KDS {s.version ?? '-'} · {s.score.toFixed(1)}
              </span>
            </button>
            {open === i && <pre className="source-text">{s.text}</pre>}
          </li>
        ))}
      </ol>
    </details>
  )
}
