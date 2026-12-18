import { useEffect, useState, type ReactNode } from 'react'
import { unitCode, unitLabel } from '@/model/unit-code'
import { Panel } from '@xyflow/react'
import { AnimatePresence, motion } from 'motion/react'
import { ChevronRight, CircleHelp, X } from 'lucide-react'
import type { SutraState } from '@/model/state'
import { ROLE_INFO, ROLE_ORDER, ancestry } from '@/model/vsm'
import { Button } from '@/components/ui/button'

const INTRO_KEY = 'sutra.vsm-intro-seen'

function seen() {
  try {
    return localStorage.getItem(INTRO_KEY) === '1'
  } catch {
    return false
  }
}

/** The path from the root to the open unit (Root › Practice › Quiz); each step opens that unit's diagram. */
export function Crumbs({ state, at, onAt }: { state: SutraState; at: string; onAt: (id: string) => void }) {
  const path = ancestry(state, at).slice(0, -1)
  return (
    <>
      {path.map((id) => (
        <span key={id} className="flex min-w-0 shrink items-center gap-1">
          <button
            type="button"
            className="min-w-0 truncate rounded-md px-1.5 py-1 text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground"
            onClick={() => onAt(id)}
            data-testid={`crumb-${id}`}
            title={unitLabel(state, id)}
          >
            {unitCode(state, id) ?? state.units[id]?.title ?? id}
          </button>
          <ChevronRight className="size-3.5 shrink-0 text-faint" aria-hidden />
        </span>
      ))}
    </>
  )
}

/** The path and the unit title over the canvas (the title opens the unit panel), and the help button. */
export function TopBar({ state, at, onUnit, onHelp, crumbs, extra }: { state: SutraState; at: string; onUnit: (id: string) => void; onHelp: () => void; crumbs?: ReactNode; extra?: ReactNode }) {
  const u = state.units[at]
  return (
    <Panel position="top-left" className="!m-3 flex max-w-[calc(100%-220px)] items-center gap-1 max-sm:max-w-[calc(100%-24px)]">
      <nav aria-label="Unit path" className="flex min-w-0 items-center gap-1 rounded-lg border bg-panel/90 px-1 py-0.5 shadow-xs backdrop-blur">
        {crumbs}
        <button
          type="button"
          className="min-w-0 truncate rounded-md px-2 py-1 text-[13px] font-semibold tracking-[-0.01em] hover:bg-accent"
          onClick={() => onUnit(at)}
          title={`Open ${u?.title ?? at}'s panel`}
          data-testid="vsm-title"
        >
          {unitLabel(state, at)}
        </button>
      </nav>
      <Button variant="ghost" size="icon-sm" className="bg-panel/80 backdrop-blur" onClick={onHelp} aria-label="How Sutra organises work">
        <CircleHelp />
      </Button>
      {extra}
    </Panel>
  )
}

/** The one-time "how Sutra organises work" card (decision 6). It comes back from the help button. */
export function useIntro() {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!seen()) setOpen(true)
  }, [])
  const close = () => {
    setOpen(false)
    try {
      localStorage.setItem(INTRO_KEY, '1')
    } catch {
      // private mode: it shows again next time
    }
  }
  return { open, show: () => setOpen(true), close }
}

export function Intro({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="pointer-events-none absolute inset-0 z-20 flex items-start justify-center overflow-y-auto p-4 pt-16"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
        >
          <motion.section
            role="dialog"
            aria-labelledby="vsm-intro-title"
            className="pointer-events-auto w-full max-w-[440px] rounded-2xl border bg-panel/95 p-5 shadow-[0_24px_60px_-24px_rgb(0_0_0/0.45)] backdrop-blur"
            initial={{ y: 10, scale: 0.98 }}
            animate={{ y: 0, scale: 1 }}
            transition={{ duration: 0.25, ease: [0.2, 0.8, 0.2, 1] }}
            data-testid="vsm-intro"
          >
            <div className="flex items-start gap-2">
              <h2 id="vsm-intro-title" className="flex-1 text-[15px] font-semibold tracking-[-0.01em]">
                How Sutra organises work
              </h2>
              <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close">
                <X />
              </Button>
            </div>
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted-foreground">
              Every unit of work is a small organisation of its own, drawn the way Stafford Beer drew a viable system. Each has the same roles:
            </p>
            <dl className="mt-3 space-y-1.5 text-[12.5px]">
              <Row name="You" code="" text="approvals, questions and alarms end with you" />
              {ROLE_ORDER.map((r) => (
                <Row key={r} name={ROLE_INFO[r].name} code={ROLE_INFO[r].code} text={ROLE_INFO[r].purpose} />
              ))}
            </dl>
            <p className="mt-3 text-[12px] leading-relaxed text-muted-foreground">
              A circle under Workers is a child unit: click it to open its own diagram. Lights show what each role is doing: <Light c="var(--state-working)" /> working,{' '}
              <Light c="var(--state-blocked)" /> waiting on you, <Light c="var(--state-final)" /> or <Light c="var(--state-failed)" /> just finished. The red line on the right is the alarm line: problems from any depth go straight to you.
            </p>
            <div className="mt-4 flex justify-end">
              <Button size="sm" onClick={onClose}>
                Got it
              </Button>
            </div>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>
  )
}

function Row({ name, code, text }: { name: string; code: string; text: string }) {
  return (
    <div className="flex gap-2">
      <dt className="w-[104px] shrink-0 font-medium">
        {name} {code && <span className="font-mono text-[10.5px] font-normal text-faint">{code}</span>}
      </dt>
      <dd className="text-muted-foreground">{text}</dd>
    </div>
  )
}

const Light = ({ c }: { c: string }) => <span className="inline-block size-[7px] rounded-full align-middle" style={{ background: c }} />
