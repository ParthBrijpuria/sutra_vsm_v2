import { useId, useState, type ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { cn } from '@/lib/utils'

/**
 * "Short first, detail on demand" (docs/intake-redesign.md, decision 12): a short line that opens a
 * clean dropdown with the detail. With no children it renders the short line alone.
 */
export function Disclosure({
  summary,
  children,
  defaultOpen = false,
  className,
  summaryClassName,
  label,
  testId,
}: {
  summary: ReactNode
  children?: ReactNode
  defaultOpen?: boolean
  className?: string
  summaryClassName?: string
  /** For screen readers when `summary` isn't text, e.g. "Audit details". */
  label?: string
  testId?: string
}) {
  const [open, setOpen] = useState(defaultOpen)
  const id = useId()
  if (children === undefined || children === null || children === false) {
    return (
      <div className={cn('text-[12.5px]', summaryClassName, className)} data-testid={testId}>
        {summary}
      </div>
    )
  }
  return (
    <div className={className} data-testid={testId} data-open={open || undefined}>
      <button
        type="button"
        className={cn(
          'group flex w-full items-start gap-1.5 rounded-md text-left text-[12.5px] leading-snug outline-none focus-visible:ring-2 focus-visible:ring-ring/50',
          summaryClassName,
        )}
        aria-expanded={open}
        aria-controls={id}
        aria-label={label}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="min-w-0 flex-1">{summary}</span>
        <ChevronRight
          className={cn('mt-[2px] size-3.5 shrink-0 text-faint transition-transform group-hover:text-muted-foreground motion-reduce:transition-none', open && 'rotate-90')}
          aria-hidden
        />
      </button>
      {open && (
        <div id={id} className="mt-1.5 border-l-2 border-border/70 pl-2.5 text-[12px] leading-relaxed text-foreground/90">
          {children}
        </div>
      )}
    </div>
  )
}

/** Long text shows its first `lines` lines, then "more" (chat answers, notes). */
export function MoreText({ text, lines = 2, className }: { text: string; lines?: 2 | 3 | 4; className?: string }) {
  const [open, setOpen] = useState(false)
  const long = text.length > lines * 90 || text.split('\n').length > lines
  const clamp = { 2: 'line-clamp-2', 3: 'line-clamp-3', 4: 'line-clamp-4' }[lines]
  return (
    <div className={className}>
      <div className={cn('whitespace-pre-wrap', long && !open && clamp)}>{text}</div>
      {long && (
        <button type="button" className="mt-0.5 text-[11.5px] font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline" onClick={() => setOpen((o) => !o)}>
          {open ? 'less' : 'more'}
        </button>
      )}
    </div>
  )
}
