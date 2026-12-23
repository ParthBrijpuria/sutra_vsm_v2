import { useState } from 'react'
import { motion } from 'motion/react'
import { ArrowRight } from 'lucide-react'
import { getStore } from '@/store/store'
import { navigate } from '@/hooks/use-route'
import { BUDGET_PRESETS, PRESET_LABEL, type PresetName } from '@/lib/presets'
import { duration, money } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { AttachButton, AttachChips, AttachDropZone, useAttachments } from '@/components/attachments/attachments'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

const slug = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 40) || 'project'

/** New project (Q48): goal, workspace, budget bundle and goal brief. Intake starts right after. */
export function NewProjectView() {
  const [goal, setGoal] = useState('')
  const [name, setName] = useState('')
  const [workspace, setWorkspace] = useState('')
  const [preset, setPreset] = useState<PresetName>('medium')
  const [scope, setScope] = useState('')
  const [forbidden, setForbidden] = useState('')
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const att = useAttachments()

  const autoName = goal.trim().split(/\s+/).slice(0, 8).join(' ')
  const autoWorkspace = `~/Sutra/${slug(name || autoName)}`

  const create = async () => {
    if (!goal.trim() || att.uploading) return
    setBusy(true)
    setError(null)
    try {
      const store = getStore()
      const p = await store.source.createProject({
        name: (name || autoName).trim(),
        goal: goal.trim(),
        workspace: (workspace || autoWorkspace).trim(),
        budget: BUDGET_PRESETS[preset],
        goal_brief: {
          kind: 'goal_brief',
          scope: scope.trim(),
          rules: [],
          forbidden: forbidden
            .split('\n')
            .map((l) => l.trim())
            .filter(Boolean),
          allowed_connectors: [],
          outbound_requires_approval: true,
        },
        ...(att.ids.length ? { attachments: att.ids } : {}),
      })
      att.clear()
      store.summaries[p.id] = p
      store.ensure(p.id)
      await store.refreshProjects()
      navigate({ name: 'project', projectId: p.id, unitId: null, view: null })
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="scrollbar-thin h-full overflow-y-auto">
      <motion.div
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: [0.2, 0.8, 0.2, 1] }}
        className="mx-auto max-w-[620px] space-y-8 px-6 pt-16 pb-16"
      >
        <div className="space-y-1.5">
          <h1 className="text-[24px] font-semibold tracking-[-0.02em]">New project</h1>
          <p className="text-[13.5px] text-muted-foreground">Describe the goal. Sutra asks a few questions, then proposes an organisation for you to approve.</p>
        </div>

        <AttachDropZone att={att} className="rounded-2xl border bg-card shadow-xs transition-[border-color,box-shadow] focus-within:border-foreground/30 focus-within:shadow-sm">
          <textarea
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void create()
            }}
            autoFocus
            rows={4}
            placeholder="What should Sutra do? For example: build an expense-sharing web app for students."
            className="block w-full resize-none bg-transparent px-4 pt-4 pb-2 text-[15px] leading-relaxed outline-none placeholder:text-faint"
            aria-label="Goal"
          />
          <AttachChips att={att} className="px-3 pb-2" />
          <div className="flex items-center gap-2 px-2 pb-2">
            <AttachButton att={att} disabled={busy} />
            <span className="text-[11px] text-faint">Attach mockups, briefs or data · Ctrl + Enter to start</span>
          </div>
        </AttachDropZone>

        <div className="space-y-2.5">
          <Label className="text-[12.5px]">Budget bundle</Label>
          <div className="grid grid-cols-3 gap-2" role="radiogroup">
            {(Object.keys(BUDGET_PRESETS) as PresetName[]).map((p) => {
              const b = BUDGET_PRESETS[p]
              const on = p === preset
              return (
                <button
                  key={p}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => setPreset(p)}
                  className={cn('rounded-xl border px-3.5 py-3 text-left transition-all', on ? 'border-foreground/60 bg-accent ring-[3px] ring-foreground/8' : 'hover:border-foreground/25')}
                >
                  <div className="text-[13px] font-medium">{PRESET_LABEL[p]}</div>
                  <div className="tabular mt-1 text-[11.5px] text-muted-foreground">
                    {money(b.cost_usd, 0)} · {b.turns} turns · {duration(b.seconds)}
                  </div>
                </button>
              )
            })}
          </div>
          <p className="text-[11.5px] text-muted-foreground">Each unit gets what its work is expected to need. One shared margin covers whichever runs over.</p>
        </div>

        {!more ? (
          <button type="button" onClick={() => setMore(true)} className="text-[12.5px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
            Name, workspace and goal brief
          </button>
        ) : (
          <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} className="space-y-5 overflow-hidden">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Name">
                <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={autoName || 'Project name'} />
              </Field>
              <Field label="Workspace folder" hint="Created if it doesn't exist. Sutra never acts outside it.">
                <Input value={workspace} onChange={(e) => setWorkspace(e.target.value)} placeholder={autoWorkspace} className="font-mono text-[12.5px]" />
              </Field>
            </div>
            <Field label="Scope and definition of done">
              <Textarea value={scope} onChange={(e) => setScope(e.target.value)} placeholder="What's in, what's out, what done looks like" className="min-h-20" />
            </Field>
            <Field label="Must not do" hint="One per line. Child units can only narrow this, never widen it.">
              <Textarea value={forbidden} onChange={(e) => setForbidden(e.target.value)} placeholder={'Spend money\nEmail anyone'} className="min-h-16" />
            </Field>
          </motion.div>
        )}

        {error && <p className="text-[12.5px] text-failed">{error}</p>}

        <div className="flex justify-end">
          <Button size="lg" disabled={!goal.trim() || busy || att.uploading} onClick={() => void create()} className="px-4">
            Start intake <ArrowRight />
          </Button>
        </div>
      </motion.div>
    </div>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-[12.5px] font-medium">{label}</span>
      {children}
      {hint && <span className="block text-[11.5px] text-muted-foreground">{hint}</span>}
    </label>
  )
}
