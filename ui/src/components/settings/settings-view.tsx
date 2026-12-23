import { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { CircleCheck, CircleX, Mail, Plug, Plus, X } from 'lucide-react'
import type { HealthStatus, Settings } from '@/contracts/types'
import { getStore } from '@/store/store'
import { BUDGET_PRESETS, PRESET_LABEL, type PresetName } from '@/lib/presets'
import { bundle } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

const ROLES: { key: string; label: string; hint: string }[] = [
  { key: 's5', label: 'Policy (S5)', hint: 'Identity, escalations, follow-up classification' },
  { key: 's4', label: 'Strategist (S4)', hint: 'Activities, complexity, impact' },
  { key: 's3', label: 'Manager (S3)', hint: 'Contracts, splits, integration' },
  { key: 's3*', label: 'Auditor (S3*)', hint: 'Checks deliverables' },
  { key: 'leaf', label: 'Workers', hint: 'Do the work' },
  { key: 's2', label: 'S2 checks', hint: 'Conflicts in meaning' },
]
const MODELS = ['opus', 'sonnet', 'haiku']
export const GMAIL = 'claude.ai Gmail'

const lines = (s: string) =>
  s
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)

/** Settings (Q53, F1). */
export function SettingsView() {
  const [saved, setSaved] = useState<Settings | null>(null)
  const [s, setS] = useState<Settings | null>(null)
  const [available, setAvailable] = useState<string[]>([])
  const [health, setHealth] = useState<HealthStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const src = getStore().source
    src.getSettings().then((v) => (setSaved(v), setS(structuredClone(v)))).catch((e) => setError(String(e)))
    src.connectors().then(setAvailable).catch(() => setAvailable([]))
    src.health().then(setHealth).catch(() => setHealth(null))
  }, [])

  if (!s) return <div className="p-10 text-[13px] text-muted-foreground">{error ?? 'Loading settings…'}</div>

  const dirty = JSON.stringify(s) !== JSON.stringify(saved)
  const policy = s.organisation_policy ?? { kind: 'organisation' as const }
  const allowed = policy.allowed_connectors ?? []
  const setPolicy = (patch: Partial<typeof policy>) => setS({ ...s, organisation_policy: { ...policy, ...patch } })
  const addConnector = (c: string) => !allowed.includes(c) && setPolicy({ allowed_connectors: [...allowed, c] })
  const removeConnector = (c: string) => setPolicy({ allowed_connectors: allowed.filter((x) => x !== c) })
  const others = available.filter((c) => !allowed.includes(c) && c !== GMAIL)
  const gmailOffered = !allowed.includes(GMAIL) && (available.length === 0 || available.includes(GMAIL))
  const num = (v: string, fallback: number) => (Number.isFinite(Number(v)) && v !== '' ? Number(v) : fallback)

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      const v = await getStore().source.putSettings(s)
      setSaved(v)
      setS(structuredClone(v))
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="scrollbar-thin h-full overflow-y-auto" data-testid="settings">
      <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }} className="mx-auto max-w-[720px] space-y-10 px-6 pt-12 pb-28">
        <div className="space-y-1.5">
          <h1 className="text-[24px] font-semibold tracking-[-0.02em]">Settings</h1>
          <p className="text-[13.5px] text-muted-foreground">These apply to every project. A project's goal brief and each child identity can only narrow them.</p>
        </div>

        {health && (
          <div className="flex items-center gap-2.5 rounded-xl border px-4 py-3 text-[12.5px]">
            {health.claude_cli_found && health.logged_in ? <CircleCheck className="size-4 text-final" /> : <CircleX className="size-4 text-failed" />}
            <span>
              Claude CLI {health.claude_cli_found ? health.claude_cli_version || 'found' : 'not found'}
              {health.claude_cli_found && (health.logged_in ? ' · logged in' : ' · not logged in')}
            </span>
            {health.detail && <span className="text-muted-foreground">· {health.detail}</span>}
          </div>
        )}

        <Group title="Models" description="The model each role runs on.">
          <div className="divide-y rounded-xl border">
            {ROLES.map((r) => (
              <div key={r.key} className="flex items-center gap-3 px-4 py-2.5">
                <div className="min-w-0 flex-1">
                  <div className="text-[13px] font-medium">{r.label}</div>
                  <div className="text-[11.5px] text-muted-foreground">{r.hint}</div>
                </div>
                <Select value={s.models?.[r.key] ?? ''} onValueChange={(v) => setS({ ...s, models: { ...s.models, [r.key]: v } })}>
                  <SelectTrigger size="sm" className="w-32" aria-label={`${r.label} model`}>
                    <SelectValue placeholder="Default" />
                  </SelectTrigger>
                  <SelectContent>
                    {[...new Set([...MODELS, s.models?.[r.key]].filter(Boolean) as string[])].map((m) => (
                      <SelectItem key={m} value={m}>
                        {m.charAt(0).toUpperCase() + m.slice(1)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ))}
          </div>
        </Group>

        <Group title="Limits">
          <div className="grid gap-3 sm:grid-cols-2">
            <NumberField label="Maximum depth" hint="How many levels the organisation may grow" value={s.max_depth ?? 3} min={0} onChange={(v) => setS({ ...s, max_depth: num(v, 3) })} />
            <NumberField label="Concurrent CLI processes" hint="Workers and audits, across all projects; planning may use two more" value={s.max_concurrent_calls ?? 4} min={1} onChange={(v) => setS({ ...s, max_concurrent_calls: num(v, 4) })} />
            <NumberField label="Kept when an estimate is missing" suffix="%" hint="What a unit that splits keeps of its budget; with estimates, Sutra works it out" value={Math.round((s.reserve_fraction ?? 0.15) * 100)} min={0} max={99} onChange={(v) => setS({ ...s, reserve_fraction: num(v, 15) / 100 })} />
            <NumberField label="Retries per failed CLI call" value={s.call_retries ?? 2} min={0} onChange={(v) => setS({ ...s, call_retries: num(v, 2) })} />
            <NumberField label="Improve rounds before the audit" hint="At most this many, while it still finds something to change; 0 turns it off" value={s.improve_rounds ?? 2} min={0} max={5} onChange={(v) => setS({ ...s, improve_rounds: num(v, 2) })} />
            <NumberField label="Problem reports per worker" hint="How often a worker may say that something stops it, before you are asked" value={s.limit_reports ?? 3} min={1} onChange={(v) => setS({ ...s, limit_reports: num(v, 3) })} />
          </div>
          <div className="flex flex-wrap items-center gap-3 rounded-xl border px-4 py-2.5">
            <div className="min-w-48 flex-1">
              <div className="text-[13px] font-medium">Final check of split work</div>
              <div className="text-[11.5px] text-muted-foreground">
                {s.parent_check === 'focused' ? "Checks what the parts' own checks don't show, and whether the parts fit together. Quicker and cheaper." : 'Checks every requirement again, also what was checked in the parts. The most careful.'}
              </div>
            </div>
            <Select value={s.parent_check ?? 'full'} onValueChange={(v) => setS({ ...s, parent_check: v as Settings['parent_check'] })}>
              <SelectTrigger size="sm" className="w-44" aria-label="Final check of split work">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="full">Everything again</SelectItem>
                <SelectItem value="focused">Only what is new</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </Group>

        <Group title="Algedonic signals" description="When a signal bypasses the levels and comes straight to you.">
          <div className="grid gap-3 sm:grid-cols-2">
            <NumberField
              label="Low budget below"
              suffix="%"
              value={Math.round((s.thresholds?.low_budget_fraction ?? 0.1) * 100)}
              min={0}
              max={100}
              onChange={(v) => setS({ ...s, thresholds: { ...s.thresholds, low_budget_fraction: num(v, 10) / 100 } })}
            />
            <NumberField
              label="Audit failures in a row"
              value={s.thresholds?.repeated_audit_failures ?? 3}
              min={1}
              onChange={(v) => setS({ ...s, thresholds: { ...s.thresholds, repeated_audit_failures: num(v, 3) } })}
            />
          </div>
          <p className="text-[11.5px] text-muted-foreground">Policy violations, S3 and S4 deadlocks, and splits beyond the depth cap or root budget always signal.</p>
        </Group>

        <Group title="Organisation policy" description="Rules that bind every project.">
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium">Rules</span>
            <Textarea
              value={(policy.rules ?? []).join('\n')}
              onChange={(e) => setPolicy({ rules: e.target.value.split('\n') })}
              onBlur={(e) => setPolicy({ rules: lines(e.target.value) })}
              placeholder="One rule per line, e.g. Write in British English"
              className="min-h-24 text-[13px]"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium">Never do</span>
            <Textarea
              value={(policy.forbidden ?? []).join('\n')}
              onChange={(e) => setPolicy({ forbidden: e.target.value.split('\n') })}
              onBlur={(e) => setPolicy({ forbidden: lines(e.target.value) })}
              placeholder="One per line, e.g. Spend money"
              className="min-h-20 text-[13px]"
            />
          </label>
          <div className="flex items-center justify-between rounded-xl border px-4 py-3">
            <div>
              <div className="text-[13px] font-medium">Ask before outbound actions</div>
              <div className="text-[11.5px] text-muted-foreground">Sending, posting or anything irreversible waits for you. "Allow for this run" is always offered.</div>
            </div>
            <Switch checked={policy.outbound_requires_approval ?? true} onCheckedChange={(v) => setPolicy({ outbound_requires_approval: v })} aria-label="Ask before outbound actions" />
          </div>
        </Group>

        <Group title="Connectors" description="Which of your Claude connectors workers may use. None are on by default: each one adds to the cost of every call.">
          <div className="space-y-2" data-testid="connectors">
            {allowed.length === 0 ? (
              <div className="rounded-xl border border-dashed px-4 py-4 text-[12.5px] text-muted-foreground">No connectors. Units work with files and the web only.</div>
            ) : (
              <ul className="divide-y rounded-xl border">
                {allowed.map((c) => (
                  <li key={c} className="flex items-center gap-2.5 px-4 py-2.5 text-[13px]">
                    {c === GMAIL ? <Mail className="size-4 text-muted-foreground" /> : <Plug className="size-4 text-muted-foreground" />}
                    <span className="flex-1">{c.replace(/^claude\.ai /, '')}</span>
                    <Button variant="ghost" size="icon-xs" onClick={() => removeConnector(c)} aria-label={`Remove ${c}`}>
                      <X />
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex flex-wrap gap-2">
              {gmailOffered && (
                <Button variant="outline" size="sm" onClick={() => addConnector(GMAIL)}>
                  <Mail /> Add Gmail
                </Button>
              )}
              {others.length > 0 && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="ghost" size="sm">
                      <Plus /> Add another
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-60">
                    <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">Connectors your Claude CLI can see</DropdownMenuLabel>
                    {others.map((c) => (
                      <DropdownMenuItem key={c} onSelect={() => addConnector(c)}>
                        {c.replace(/^claude\.ai /, '')}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </div>
            <p className="text-[11.5px] text-muted-foreground">Outbound actions through a connector still ask first.</p>
          </div>
        </Group>

        <Group title="Budget presets" description="Offered when you start a project and when you send a change request.">
          <div className="grid gap-2 sm:grid-cols-3">
            {(Object.keys(BUDGET_PRESETS) as PresetName[]).map((p) => (
              <div key={p} className="rounded-xl border px-3.5 py-3">
                <div className="text-[13px] font-medium">{PRESET_LABEL[p]}</div>
                <div className="tabular mt-1 text-[11.5px] text-muted-foreground">{bundle(BUDGET_PRESETS[p])}</div>
              </div>
            ))}
          </div>
        </Group>
      </motion.div>

      <AnimatePresence>
        {(dirty || error) && (
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 16 }}
            transition={{ duration: 0.25, ease: [0.2, 0.8, 0.2, 1] }}
            className="pointer-events-none fixed right-0 bottom-0 left-64 flex justify-center p-4"
            data-testid="settings-savebar"
          >
            <div className="pointer-events-auto flex items-center gap-3 rounded-xl border bg-panel/95 py-2 pr-2 pl-4 shadow-[0_12px_40px_-16px_rgb(0_0_0/0.35)] backdrop-blur">
              <span className={cn('text-[12.5px]', error ? 'text-failed' : 'text-muted-foreground')}>{error ?? 'You have unsaved changes'}</span>
              <Button variant="ghost" size="sm" onClick={() => (saved && setS(structuredClone(saved)), setError(null))}>
                Discard
              </Button>
              <Button size="sm" disabled={busy || !dirty} onClick={() => void save()}>
                Save
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

function Group({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-[14px] font-semibold">{title}</h2>
        {description && <p className="text-[12.5px] text-muted-foreground">{description}</p>}
      </div>
      {children}
    </section>
  )
}

function NumberField({ label, hint, value, onChange, min, max, suffix }: { label: string; hint?: string; value: number; onChange: (v: string) => void; min?: number; max?: number; suffix?: string }) {
  return (
    <label className="flex items-center gap-3 rounded-xl border px-4 py-2.5">
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-medium">{label}</span>
        {hint && <span className="block text-[11.5px] text-muted-foreground">{hint}</span>}
      </span>
      <span className="flex items-center gap-1">
        <Input type="number" value={value} min={min} max={max} onChange={(e) => onChange(e.target.value)} className="tabular h-7 w-16 text-right text-[13px]" />
        {suffix && <span className="text-[12px] text-muted-foreground">{suffix}</span>}
      </span>
    </label>
  )
}
