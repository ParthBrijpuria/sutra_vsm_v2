import { useCallback, useEffect, useState } from 'react'
import { motion } from 'motion/react'
import { ChevronRight, FolderOpen, GraduationCap, Package, Route as RouteIcon, Search, Trash2 } from 'lucide-react'
import type { Settings } from '@/contracts/types'
import type { LibraryItem, LibraryKind, LibraryList } from '@/source/types'
import { getStore } from '@/store/store'
import { plural, relative } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { ConfirmDialog } from '@/components/common/confirm-dialog'

const KINDS: { key: LibraryKind; label: string; one: string; icon: typeof Package }[] = [
  { key: 'artifact', label: 'Deliverables', one: 'Deliverable', icon: Package },
  { key: 'method', label: 'Methods', one: 'Method', icon: RouteIcon },
  { key: 'lesson', label: 'Lessons', one: 'Lesson', icon: GraduationCap },
]

/** What earlier projects left behind (sutra/library): search it, look inside, delete, or turn it off. */
export function LibraryView() {
  const [list, setList] = useState<LibraryList | null>(null)
  const [q, setQ] = useState('')
  const [kind, setKind] = useState<LibraryKind | null>(null)
  const [doomed, setDoomed] = useState<LibraryItem | null>(null)
  const [error, setError] = useState<string | null>(null)
  const src = getStore().source

  const load = useCallback((text: string) => src.library(text).then((l) => (setList(l), setError(null))).catch((e) => setError(String(e))), [src])
  useEffect(() => {
    let current = true
    const t = setTimeout(() => {
      src.library(q).then((l) => current && (setList(l), setError(null))).catch((e) => current && setError(String(e)))
    }, q ? 150 : 0)
    return () => {
      current = false
      clearTimeout(t)
    }
  }, [q, src])

  const toggle = async (on: boolean) => {
    try {
      // `library_enabled` isn't in the generated contracts yet.
      await src.putSettings({ ...(await src.getSettings()), library_enabled: on } as Settings)
      await load(q)
    } catch (e) {
      setError(String(e))
    }
  }
  const remove = (i: LibraryItem) => void src.deleteLibraryItem(i.id).then(() => load(q)).catch(() => {})

  if (!list) return <div className="p-10 text-[13px] text-muted-foreground">{error ?? 'Loading the library…'}</div>
  const shown = list.items.filter((i) => !kind || i.kind === kind)

  return (
    <div className="scrollbar-thin h-full overflow-y-auto" data-testid="library">
      <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }} className="mx-auto max-w-[720px] space-y-6 px-6 pt-12 pb-16">
        <div className="space-y-1.5">
          <h1 className="text-[24px] font-semibold tracking-[-0.02em]">Library</h1>
          <p className="text-[13.5px] text-muted-foreground">What your finished projects made, how they did it and what went wrong. New projects look here first. It stays on this computer.</p>
        </div>

        <div className="flex items-center justify-between gap-4 rounded-xl border px-4 py-3">
          <div>
            <div className="text-[13px] font-medium">Use the library</div>
            <div className="text-[11.5px] text-muted-foreground">
              {list.enabled ? 'Finished projects are kept, and close matches are offered to new ones.' : 'Off: nothing new is kept and nothing is offered. What is already here stays until you delete it.'}
            </div>
          </div>
          <Switch checked={list.enabled} onCheckedChange={(v) => void toggle(v)} aria-label="Use the library" />
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-48 flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" aria-label="Search the library" className="pl-8 text-[13px]" />
            </div>
            <div className="flex rounded-lg bg-subtle p-0.5" role="radiogroup" aria-label="Kind">
              {[{ key: null, label: 'All' }, ...KINDS].map((k) => (
                <button
                  key={k.label}
                  type="button"
                  role="radio"
                  aria-checked={kind === k.key}
                  onClick={() => setKind(k.key)}
                  className={cn('rounded-md px-2.5 py-1 text-[12px] transition-colors', kind === k.key ? 'bg-card font-medium shadow-xs' : 'text-muted-foreground hover:text-foreground')}
                >
                  {k.label}
                </button>
              ))}
            </div>
          </div>
          {error && <p className="text-[12.5px] text-failed">{error}</p>}
          {shown.length === 0 ? (
            <div className="rounded-xl border border-dashed px-4 py-8 text-center text-[12.5px] text-muted-foreground">
              {q || kind ? 'Nothing here matches.' : 'Nothing yet. When a project is ready, its deliverables, method and lessons appear here.'}
            </div>
          ) : (
            <ul className="divide-y rounded-xl border">
              {shown.map((i) => (
                <Row key={i.id} item={i} onDelete={() => setDoomed(i)} onReveal={() => void src.revealLibraryItem(i.id).catch(() => {})} />
              ))}
            </ul>
          )}
        </div>
      </motion.div>
      <ConfirmDialog
        open={!!doomed}
        onOpenChange={(v) => !v && setDoomed(null)}
        title={`Delete “${doomed?.title ?? ''}”?`}
        description="It won't be offered to new projects and won't be added again. The project it came from, and projects that reused it, keep their own copies."
        confirmLabel="Delete"
        cancelLabel="Cancel"
        destructive
        onConfirm={() => doomed && remove(doomed)}
      />
    </div>
  )
}

function Row({ item, onDelete, onReveal }: { item: LibraryItem; onDelete: () => void; onReveal: () => void }) {
  const [open, setOpen] = useState(false)
  const kind = KINDS.find((k) => k.key === item.kind) ?? KINDS[0]
  return (
    <li className="group" data-testid="library-item" data-kind={item.kind}>
      <div className="flex items-start gap-1 pr-2">
        <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex min-w-0 flex-1 items-start gap-3 py-3 pl-4 text-left">
          <kind.icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label={kind.one} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[13px] font-medium">{item.title}</span>
            {item.what && <span className={cn('block text-[12.5px] text-muted-foreground', !open && 'truncate')}>{item.what}</span>}
            <span className="mt-0.5 block text-[11.5px] text-muted-foreground">
              From {item.project_name} · {relative(item.updated_at)}
            </span>
          </span>
          <span className={cn('tabular mt-0.5 shrink-0 text-[11.5px]', item.reused ? 'font-medium' : 'text-muted-foreground')}>{item.reused ? `Reused ${plural(item.reused, 'time')}` : 'Not reused yet'}</span>
          <ChevronRight className={cn('mt-1 size-3.5 shrink-0 text-muted-foreground transition-transform', open && 'rotate-90')} aria-hidden />
        </button>
        <Button variant="ghost" size="icon-xs" className="mt-2.5 text-muted-foreground hover:text-failed" onClick={onDelete} aria-label={`Delete ${item.title}`}>
          <Trash2 />
        </Button>
      </div>
      {open && <Details item={item} onReveal={onReveal} />}
    </li>
  )
}

function Details({ item, onReveal }: { item: LibraryItem; onReveal: () => void }) {
  const d = item.data
  const run = d.run_command || d.serve_command
  return (
    <dl className="space-y-3 pr-4 pb-4 pl-11 text-[12.5px]">
      <Fact label="The goal it served">{item.goal}</Fact>
      {run && (
        <Fact label="How to run it">
          <code className="font-mono text-[12px] break-all">{run}</code>
        </Fact>
      )}
      {!!d.scripts?.length && (
        <Fact label="Scripts that can be run again">
          {d.scripts.map((s) => (
            <code key={s.path} className="block font-mono text-[12px] break-all">
              {s.usage || s.path}
            </code>
          ))}
        </Fact>
      )}
      {d.models && Object.keys(d.models).length > 0 && (
        <Fact label="Models">
          {Object.entries(d.models)
            .map(([role, model]) => `${role === 'leaf' ? 'units' : role.toUpperCase()} ${model}`)
            .join(', ')}
        </Fact>
      )}
      {d.criteria?.map((c) => (
        <Fact key={c.criterion} label={`Failed ${plural(c.times, 'time')}: ${c.criterion}`}>
          {c.saw}
          {c.fixed_by && <span className="block text-muted-foreground">Fixed by: {c.fixed_by}</span>}
        </Fact>
      ))}
      {d.answers?.map((a) => (
        <Fact key={a.question} label={a.question}>
          {a.answer}
        </Fact>
      ))}
      {item.reused_by.length > 0 && <Fact label="Reused by">{item.reused_by.join(', ')}</Fact>}
      {!!d.files?.length && (
        <Fact label="Files">
          {d.files.slice(0, 8).map((f) => (
            <span key={f.path} className="block font-mono text-[12px] break-all">
              {f.path}
            </span>
          ))}
          {d.files.length > 8 && <span className="text-muted-foreground">and {d.files.length - 8} more</span>}
          <Button variant="outline" size="xs" className="mt-2" onClick={onReveal}>
            <FolderOpen /> Show in folder
          </Button>
        </Fact>
      )}
      {!!d.skipped?.length && <Fact label="Left out">{d.skipped.join('; ')}</Fact>}
    </dl>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] font-medium text-muted-foreground">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}
