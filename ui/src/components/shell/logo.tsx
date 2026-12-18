import { cn } from '@/lib/utils'

// The Sutra symbol (brand 127, small-size cut): an orange ribbon between two outline strokes.
// The strokes are brand ink (#261932) in light mode and a light ink in dark mode; the orange stays.
const STROKES = 'M107 73 C151 1 211 6 221 41 M124 74 C155 26 194 18 222 46 M122 127 C93 178 53 190 28 168 M144 129 C108 196 47 210 29 172'
const RIBBON =
  'M29.2 177.4C22.3 169 18.4 158 18.4 146.5C18.4 107.4 49.1 78.4 98 78.4C121.1 78.4 148.2 85.3 171.9 85.3C202.4 85.3 221.6 63.4 221.6 34.2C230.5 44.7 235 56.3 235 70.4C235 102.1 211.9 125.4 175.7 125.4C149.8 125.4 131.2 119.3 102.4 119.3C60.3 119.3 29.2 139.2 29.2 177.4Z'

export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="4 -19 246 246" className={cn('shrink-0', className)} aria-hidden>
      <path d={STROKES} fill="none" strokeWidth="9" strokeLinecap="butt" className="stroke-[#261932] dark:stroke-[#efe7dd]" />
      <path d={RIBBON} fill="#D04C1D" />
    </svg>
  )
}
