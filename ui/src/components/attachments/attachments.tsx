import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { FileSpreadsheet, FileText, FileType2, ImageIcon, Loader2, Paperclip, Pencil, Presentation, X } from 'lucide-react'
import type { UploadResult } from '@/source/types'
import { getStore } from '@/store/store'
import { ApiError } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { AnnotateDialog, type Shape } from './annotate'

// One attach control for every message box (docs/attachments.md): a paperclip, drag and drop,
// Ctrl+V paste, chips with ✕, upload progress, and inline errors.

export const MAX_FILES = 10
export const MAX_BYTES = 20 * 1024 * 1024
const EDITABLE = /\.(png|jpe?g|webp)$/i

export interface PendingFile {
  key: string
  file: File
  name: string
  /** Local preview of an image (object URL). */
  preview: string | null
  status: 'uploading' | 'ready' | 'error'
  progress: number
  upload: UploadResult | null
  error: string | null
  /** The drawing on top, once annotated: its preview and shapes (to keep editing). */
  annotated: { preview: string; shapes: Shape[] } | null
  annotating: boolean
}

let seq = 0

function kindOf(name: string): 'image' | 'pdf' | 'office' | 'text' {
  if (/\.(png|jpe?g|webp|gif)$/i.test(name)) return 'image'
  if (/\.pdf$/i.test(name)) return 'pdf'
  if (/\.(docx|xlsx|pptx)$/i.test(name)) return 'office'
  return 'text'
}

export function sizeText(n: number) {
  return n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`
}

function reason(e: unknown, name: string): string {
  if (e instanceof ApiError) {
    if (e.status === 413) return 'Over 20 MB'
    if (e.status === 415) return `Sutra can't read this type of file`
    if (e.status === 0) return `Couldn't reach Sutra`
    return e.detail || `Upload failed (${e.status})`
  }
  return `Couldn't upload ${name}`
}

/** The state of one message's attachments. Send `ids` with the message, then `clear()`. */
export function useAttachments() {
  const [files, setFiles] = useState<PendingFile[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const filesRef = useRef(files)
  filesRef.current = files

  const patch = (key: string, p: Partial<PendingFile>) => setFiles((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x)))

  const add = useCallback((list: File[] | FileList) => {
    const incoming = Array.from(list)
    if (!incoming.length) return
    const room = MAX_FILES - filesRef.current.length
    const taken = incoming.slice(0, Math.max(0, room))
    setNotice(incoming.length > taken.length ? `Up to ${MAX_FILES} files per message; ${incoming.length - taken.length} not added.` : null)
    const fresh: PendingFile[] = taken.map((file) => {
      // A pasted screenshot has a generic name; give it a readable one.
      const name = file.name && file.name !== 'image.png' ? file.name : `screenshot-${new Date().toISOString().slice(11, 19).replace(/:/g, '')}.png`
      const tooBig = file.size > MAX_BYTES
      return {
        key: `att-${++seq}`,
        file,
        name,
        preview: kindOf(name) === 'image' ? URL.createObjectURL(file) : null,
        status: tooBig ? 'error' : 'uploading',
        progress: 0,
        upload: null,
        error: tooBig ? `Over 20 MB (${sizeText(file.size)})` : null,
        annotated: null,
        annotating: false,
      }
    })
    setFiles((xs) => [...xs, ...fresh])
    for (const f of fresh) {
      if (f.status !== 'uploading') continue
      getStore()
        .source.uploadFile(f.file, f.name, { onProgress: (p) => patch(f.key, { progress: p }) })
        .then((upload) => patch(f.key, { status: 'ready', progress: 1, upload }))
        .catch((e) => patch(f.key, { status: 'error', error: reason(e, f.name) }))
    }
  }, [])

  const remove = (key: string) => {
    setFiles((xs) => {
      const x = xs.find((y) => y.key === key)
      if (x?.preview) URL.revokeObjectURL(x.preview)
      return xs.filter((y) => y.key !== key)
    })
    setNotice(null)
  }

  /** Upload the drawing over a ready image (`annotates`); the chip then shows it with a pencil badge. */
  const annotate = async (key: string, png: Blob, shapes: Shape[]) => {
    const f = filesRef.current.find((x) => x.key === key)
    if (!f?.upload) return
    patch(key, { annotating: true, error: null })
    try {
      const upload = await getStore().source.uploadFile(png, `${f.name.replace(/\.[^.]+$/, '')}.annotated.png`, { annotates: f.upload.upload_id })
      patch(key, { upload: { ...f.upload, ...upload, upload_id: f.upload.upload_id }, annotated: { preview: URL.createObjectURL(png), shapes }, annotating: false })
    } catch (e) {
      patch(key, { annotating: false, error: `The drawing didn't save: ${reason(e, f.name)}` })
    }
  }

  const clear = () => {
    for (const f of filesRef.current) if (f.preview) URL.revokeObjectURL(f.preview)
    setFiles([])
    setNotice(null)
  }

  useEffect(() => () => filesRef.current.forEach((f) => f.preview && URL.revokeObjectURL(f.preview)), [])

  const uploading = files.some((f) => f.status === 'uploading' || f.annotating)
  // Only the originals' ids: an annotated drawing goes with its original.
  const ids = files.filter((f) => f.status === 'ready' && f.upload).map((f) => f.upload!.upload_id)
  return { files, notice, add, remove, annotate, clear, uploading, ids, hasErrors: files.some((f) => f.status === 'error') }
}

export type Attachments = ReturnType<typeof useAttachments>

/** Wraps a message box: drop files onto it, or paste a screenshot into it. */
export function AttachDropZone({ att, children, className, disabled }: { att: Attachments; children: ReactNode; className?: string; disabled?: boolean }) {
  const [over, setOver] = useState(false)
  const depth = useRef(0)
  return (
    <div
      className={cn('relative', className)}
      onDragEnter={(e) => {
        if (disabled || !e.dataTransfer.types.includes('Files')) return
        depth.current += 1
        setOver(true)
      }}
      onDragOver={(e) => {
        if (disabled || !e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        e.dataTransfer.dropEffect = 'copy'
      }}
      onDragLeave={() => {
        depth.current = Math.max(0, depth.current - 1)
        if (!depth.current) setOver(false)
      }}
      onDrop={(e) => {
        if (disabled || !e.dataTransfer.files.length) return
        e.preventDefault()
        depth.current = 0
        setOver(false)
        att.add(e.dataTransfer.files)
      }}
      onPaste={(e) => {
        if (disabled) return
        const pasted = Array.from(e.clipboardData.files)
        if (!pasted.length) return
        e.preventDefault()
        att.add(pasted)
      }}
    >
      {children}
      {over && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[inherit] border-2 border-dashed border-foreground/40 bg-panel/85 text-[12.5px] font-medium backdrop-blur-[1px]">
          <Paperclip className="mr-1.5 size-3.5" /> Drop to attach
        </div>
      )}
    </div>
  )
}

/** The paperclip. */
export function AttachButton({ att, disabled, className }: { att: Attachments; disabled?: boolean; className?: string }) {
  const input = useRef<HTMLInputElement>(null)
  const full = att.files.length >= MAX_FILES
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className={cn('text-muted-foreground', className)}
        disabled={disabled || full}
        onClick={() => input.current?.click()}
        aria-label="Attach files"
        title={full ? `Up to ${MAX_FILES} files per message` : 'Attach files (or drop or paste them here)'}
        data-testid="attach-button"
      >
        <Paperclip />
      </Button>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        disabled={disabled}
        onChange={(e) => {
          if (e.target.files) att.add(e.target.files)
          e.target.value = ''
        }}
      />
    </>
  )
}

function KindIcon({ name, className }: { name: string; className?: string }) {
  const n = name.toLowerCase()
  const Icon = /\.xlsx$|\.csv$/.test(n) ? FileSpreadsheet : /\.pptx$/.test(n) ? Presentation : /\.pdf$/.test(n) ? FileType2 : /\.(png|jpe?g|webp|gif)$/.test(n) ? ImageIcon : FileText
  return <Icon className={className} aria-hidden />
}

/** The chips under a message box, and the "too many files" notice. */
export function AttachChips({ att, className }: { att: Attachments; className?: string }) {
  const [editing, setEditing] = useState<string | null>(null)
  const current = att.files.find((f) => f.key === editing) ?? null
  if (!att.files.length && !att.notice) return null
  return (
    <div className={cn('space-y-1.5', className)} data-testid="attach-chips">
      {att.files.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {att.files.map((f) => {
            const editable = EDITABLE.test(f.name) && f.status === 'ready'
            const thumb = f.status === 'error' ? null : (f.annotated?.preview ?? f.preview)
            const note = f.upload?.note
            return (
              <li
                key={f.key}
                className={cn(
                  'group/chip relative flex max-w-[240px] items-center gap-2 rounded-lg border bg-card py-1 pr-1 pl-1 text-[12px]',
                  f.status === 'error' && 'border-failed/50 bg-failed/5',
                )}
                data-testid="attach-chip"
                data-status={f.status}
                title={f.error ?? note ?? f.name}
              >
                <button
                  type="button"
                  disabled={!editable}
                  onClick={() => setEditing(f.key)}
                  className={cn('flex min-w-0 flex-1 items-center gap-2 rounded-md text-left disabled:cursor-default', editable && 'cursor-pointer hover:[&>span:first-child]:ring-2 hover:[&>span:first-child]:ring-ring/40')}
                  aria-label={editable ? `Open ${f.name} to draw on it` : f.name}
                  data-testid={editable ? 'attach-draw' : undefined}
                >
                  <span className="relative flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-md bg-subtle">
                    {thumb ? <img src={thumb} alt="" className="size-full object-cover" /> : <KindIcon name={f.name} className="size-4 text-muted-foreground" />}
                    {f.annotated && (
                      <span className="absolute right-0 bottom-0 flex size-3.5 items-center justify-center rounded-tl-md bg-neutral-900 text-white ring-1 ring-white/80" data-testid="attach-annotated">
                        <Pencil className="size-2" />
                      </span>
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{f.name}</span>
                    <span className={cn('block truncate text-[11px]', f.status === 'error' ? 'text-failed' : note ? 'text-blocked' : 'text-muted-foreground')}>
                      {f.status === 'error'
                        ? f.error
                        : f.status === 'uploading' || f.annotating
                          ? f.annotating
                            ? 'Saving the drawing…'
                            : `Uploading ${Math.round(f.progress * 100)}%`
                          : note ||
                            [sizeText(f.file.size), f.upload?.converted.length ? 'converted' : '', editable ? (f.annotated ? 'drawn on' : 'click to draw') : '']
                              .filter(Boolean)
                              .join(' · ')}
                    </span>
                  </span>
                </button>
                {(f.status === 'uploading' || f.annotating) && <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" />}
                <button
                  type="button"
                  onClick={() => att.remove(f.key)}
                  className="shrink-0 rounded p-0.5 text-faint hover:bg-accent hover:text-foreground"
                  aria-label={`Remove ${f.name}`}
                >
                  <X className="size-3.5" />
                </button>
                {f.status === 'uploading' && (
                  <span className="absolute inset-x-1 bottom-0 h-0.5 overflow-hidden rounded-full bg-subtle">
                    <span className="block h-full bg-working transition-[width] duration-150" style={{ width: `${Math.round(f.progress * 100)}%` }} />
                  </span>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {att.notice && <p className="text-[11.5px] text-failed">{att.notice}</p>}
      {current?.preview && (
        <AnnotateDialog
          open
          src={current.preview}
          name={current.name}
          initial={current.annotated?.shapes ?? []}
          onCancel={() => setEditing(null)}
          onDone={(png, shapes) => {
            setEditing(null)
            void att.annotate(current.key, png, shapes)
          }}
        />
      )}
    </div>
  )
}
