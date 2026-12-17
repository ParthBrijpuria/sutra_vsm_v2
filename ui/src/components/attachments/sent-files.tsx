import { useState } from 'react'
import { FileSpreadsheet, FileText, FileType2, ImageIcon, Pencil, Presentation } from 'lucide-react'
import type { SentFile, SutraState } from '@/model/state'
import { getStore } from '@/store/store'
import { cn } from '@/lib/utils'

/** The files sent with one message (`message_ref`), or with several (`prefix`, e.g. "follow-up:"). */
export function filesFor(s: SutraState, ref: string): SentFile[] {
  return s.attachments.filter((g) => g.messageRef === ref).flatMap((g) => g.files)
}

/** An annotated image stands in for its original: show it once, under the original's name, with the pencil badge. */
function visible(files: SentFile[]): SentFile[] {
  const replaced = new Set(files.map((f) => f.annotated_of).filter(Boolean))
  return files
    .filter((f) => !replaced.has(f.path))
    .map((f) => {
      if (!f.annotated_of) return f
      const orig = files.find((o) => o.path === f.annotated_of)
      return { ...f, name: orig?.name ?? f.name.replace(/\.annotated(\.png)$/i, '$1') }
    })
}

function Icon({ name, className }: { name: string; className?: string }) {
  const n = name.toLowerCase()
  const I = /\.xlsx$|\.csv$/.test(n) ? FileSpreadsheet : /\.pptx$/.test(n) ? Presentation : /\.pdf$/.test(n) ? FileType2 : /\.(png|jpe?g|webp|gif)$/.test(n) ? ImageIcon : FileText
  return <I className={className} aria-hidden />
}

function Thumb({ projectId, f }: { projectId: string; f: SentFile }) {
  const [broken, setBroken] = useState(false)
  const url = f.kind === 'image' && !broken ? getStore().source.fileUrl(projectId, f.path) : null
  return (
    <span className="relative flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-subtle">
      {url ? <img src={url} alt="" className="size-full object-cover" onError={() => setBroken(true)} /> : <Icon name={f.name} className="size-3.5 text-muted-foreground" />}
      {f.annotated_of && (
        <span className="absolute right-0 bottom-0 flex size-3 items-center justify-center rounded-tl bg-neutral-900 text-white ring-1 ring-white/80" aria-label="Annotated">
          <Pencil className="size-[7px]" />
        </span>
      )}
    </span>
  )
}

/** Sent attachments as chips; a click opens the file in its default app. Sent images can't be edited. */
export function SentFiles({ projectId, files, className, align = 'start' }: { projectId: string; files: SentFile[]; className?: string; align?: 'start' | 'end' }) {
  const shown = visible(files)
  if (!shown.length) return null
  const open = (f: SentFile) => void getStore().source.openFile(projectId, f.path, null).catch(() => {})
  return (
    <ul className={cn('flex flex-wrap gap-1.5', align === 'end' && 'justify-end', className)} data-testid="sent-files">
      {shown.map((f) => (
        <li key={f.path}>
          <button
            type="button"
            onClick={() => open(f)}
            className="flex max-w-[220px] items-center gap-1.5 rounded-lg border bg-card py-0.5 pr-2 pl-0.5 text-left text-[12px] text-foreground transition-colors hover:bg-accent"
            title={[f.path, f.converted.length ? `Converted: ${f.converted.map((c) => c.split('/').pop()).join(', ')}` : '', f.note].filter(Boolean).join('\n')}
            data-testid="sent-file"
          >
            <Thumb projectId={projectId} f={f} />
            <span className="min-w-0 truncate">{f.name}</span>
            {f.annotated_of && <span className="sr-only">(marked up)</span>}
            {f.note && <span className="size-1.5 shrink-0 rounded-full bg-blocked" aria-label={f.note} />}
          </button>
        </li>
      ))}
    </ul>
  )
}
