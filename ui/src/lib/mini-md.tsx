import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/**
 * A small, safe Markdown subset for agent-written prose: paragraphs, "-"/"*"/"1." lists, "#" headings
 * (shown as bold lines), `code` and **bold**. Everything else renders as plain text; no HTML is parsed.
 */

/** UTF-8 read as Latin-1/CP1252 (e.g. "â€“" for "–"), as some agent output arrives. */
const MOJIBAKE: [string, string][] = [
  ['\u00e2\u20ac\u201c', '–'],
  ['\u00e2\u20ac\u201d', '—'],
  ['\u00e2\u20ac\u2122', '’'],
  ['\u00e2\u20ac\u02dc', '‘'],
  ['\u00e2\u20ac\u0153', '“'],
  ['\u00e2\u20ac\u009d', '”'],
  ['\u00e2\u20ac\u00a6', '…'],
  ['\u00e2\u2020\u2019', '→'],
  ['\u00c2\u00a0', ' '],
]

export function fixText(text: string): string {
  let t = text
  for (const [bad, good] of MOJIBAKE) if (t.includes(bad)) t = t.split(bad).join(good)
  return t
}

function inline(text: string, key = ''): ReactNode[] {
  const out: ReactNode[] = []
  const re = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g
  let last = 0
  let m: RegExpExecArray | null
  let i = 0
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index))
    if (m[1] !== undefined)
      out.push(
        <code key={`${key}c${i++}`} className="rounded bg-subtle px-1 py-px font-mono text-[0.92em] text-foreground">
          {m[1]}
        </code>,
      )
    else
      out.push(
        <strong key={`${key}b${i++}`} className="font-semibold text-foreground">
          {m[2]}
        </strong>,
      )
    last = re.lastIndex
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

type Block = { kind: 'p' | 'h'; text: string } | { kind: 'ul' | 'ol'; items: string[] }

function blocks(src: string): Block[] {
  const out: Block[] = []
  let para: string[] = []
  const flush = () => {
    if (para.length) out.push({ kind: 'p', text: para.join(' ') })
    para = []
  }
  for (const raw of src.split('\n')) {
    const line = raw.trim()
    const ul = /^[-*•]\s+(.*)$/.exec(line)
    const ol = /^\d+[.)]\s+(.*)$/.exec(line)
    const h = /^#{1,6}\s+(.*)$/.exec(line)
    if (!line) flush()
    else if (ul || ol) {
      flush()
      const kind = ul ? 'ul' : 'ol'
      const prev = out[out.length - 1]
      const item = (ul ?? ol)![1]
      if (prev && prev.kind === kind) prev.items.push(item)
      else out.push({ kind, items: [item] })
    } else if (h) {
      flush()
      out.push({ kind: 'h', text: h[1] })
    } else if (raw.startsWith('  ') && out.length && !para.length && (out[out.length - 1].kind === 'ul' || out[out.length - 1].kind === 'ol')) {
      // A wrapped list item continues on an indented line.
      const prev = out[out.length - 1] as { items: string[] }
      prev.items[prev.items.length - 1] += ` ${line}`
    } else para.push(line)
  }
  flush()
  return out
}

export function Markdown({ text, className }: { text: string; className?: string }) {
  const bs = blocks(fixText(text))
  return (
    <div className={cn('space-y-2 text-[12.5px] leading-relaxed break-words', className)}>
      {bs.map((b, i) =>
        b.kind === 'p' ? (
          <p key={i}>{inline(b.text, `${i}`)}</p>
        ) : b.kind === 'h' ? (
          <p key={i} className="font-semibold text-foreground">
            {inline(b.text, `${i}`)}
          </p>
        ) : b.kind === 'ul' ? (
          <ul key={i} className="list-disc space-y-1 pl-4 marker:text-faint">
            {b.items.map((it, j) => (
              <li key={j}>{inline(it, `${i}-${j}`)}</li>
            ))}
          </ul>
        ) : b.kind === 'ol' ? (
          <ol key={i} className="list-decimal space-y-1 pl-4 marker:text-faint">
            {b.items.map((it, j) => (
              <li key={j}>{inline(it, `${i}-${j}`)}</li>
            ))}
          </ol>
        ) : null,
      )}
    </div>
  )
}
