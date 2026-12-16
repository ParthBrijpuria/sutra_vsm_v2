import { useState } from 'react'
import { Hand, Send, Square } from 'lucide-react'
import type { UnitModel } from '@/model/state'
import { getStore, useProjectEntry } from '@/store/store'
import { clock } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { ConfirmDialog } from '@/components/common/confirm-dialog'

/**
 * A held unit waits on the user, with no approval open: it needs a note to carry on, or a Stop.
 * `showUnit` names the unit (in the Approvals list, where cards from many units sit together).
 */
export function HeldCard({ unit, projectId, showUnit, className }: { unit: UnitModel; projectId: string; showUnit?: boolean; className?: string }) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmStop, setConfirmStop] = useState(false)
  const entry = useProjectEntry(projectId)
  const replaying = !!entry && entry.cursor !== null
  const held = unit.held
  if (!held) return null
  const src = getStore().source
  const act = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
      setNote('')
    } catch {
      // the toast says why; keep the note so it can be sent again
    } finally {
      setBusy(false)
    }
  }
  const send = () => note.trim() && void act(() => src.sendUnitNote(projectId, unit.id, note.trim()))

  return (
    <article className={cn('overflow-hidden rounded-xl border border-blocked/35 bg-card shadow-xs', className)} data-testid={`held-${unit.id}`}>
      <header className="flex items-start gap-2.5 px-3.5 pt-3">
        <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md bg-blocked/12 text-blocked">
          <Hand className="size-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="text-[11px] text-muted-foreground">
            On hold{showUnit && <> · {unit.title}</>} · {clock(held.ts)}
          </div>
          <h4 className="mt-0.5 text-[13.5px] leading-snug font-medium">Waiting for your note</h4>
        </div>
      </header>
      <div className="space-y-2.5 px-3.5 pt-2 pb-3.5">
        <p className="text-[12.5px] leading-relaxed whitespace-pre-line text-muted-foreground">{held.reason}</p>
        <Textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send()
          }}
          placeholder={`Tell ${unit.title} how to carry on…`}
          aria-label={`Note for ${unit.title}`}
          className="min-h-0 resize-none text-[12.5px]"
          rows={2}
          disabled={replaying || busy}
        />
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" disabled={replaying || busy || !note.trim()} onClick={send}>
            <Send /> Send note
          </Button>
          <Button size="sm" variant="ghost" className="text-failed" disabled={replaying || busy} onClick={() => setConfirmStop(true)}>
            <Square /> Stop {unit.title}
          </Button>
          {replaying && <span className="text-[11px] text-muted-foreground">Go back to live to answer.</span>}
        </div>
      </div>
      <ConfirmDialog
        open={confirmStop}
        onOpenChange={setConfirmStop}
        title={`Stop ${unit.title}?`}
        description="It won't carry on with this work, and there's no undo."
        confirmLabel="Stop"
        destructive
        onConfirm={() => void act(() => src.stopUnit(projectId, unit.id))}
      />
    </article>
  )
}
