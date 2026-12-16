import { cn } from '@/lib/utils'

/** Sutra's mark: a viable system inside a viable system. */
export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={cn('text-foreground', className)} aria-hidden>
      <rect x="2" y="2" width="20" height="20" rx="6" stroke="currentColor" strokeWidth="1.8" />
      <rect x="7" y="7" width="10" height="10" rx="3" stroke="currentColor" strokeWidth="1.8" opacity="0.6" />
      <circle cx="12" cy="12" r="1.6" fill="currentColor" />
    </svg>
  )
}
