import { useEffect, useState } from 'react'
import { Check, Copy, ExternalLink, FileText, FolderOpen, MoreHorizontal } from 'lucide-react'
import { getStore } from '@/store/store'
import { ApiError, errorText, toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

/**
 * A file path the user can act on. Click opens it in the default app (VS Code for .md, and so on);
 * the menu adds Show in folder and Copy path. `unitId` makes `path` relative to that unit's folder,
 * otherwise it's relative to the workspace root.
 */
export function FileChip({ projectId, path, unitId, className }: { projectId: string; path: string; unitId?: string | null; className?: string }) {
  const [done, setDone] = useState<'opened' | 'copied' | null>(null)
  useEffect(() => {
    if (!done) return
    const t = setTimeout(() => setDone(null), 1500)
    return () => clearTimeout(t)
  }, [done])

  const reveal = () => void getStore().source.revealFile(projectId, path, unitId).catch(() => {})
  const open = async () => {
    try {
      await getStore().source.openFile(projectId, path, unitId)
      setDone('opened')
    } catch (err) {
      openFailed(path, err, reveal)
    }
  }
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(path)
      setDone('copied')
    } catch {
      toast({ title: "Couldn't copy the path", detail: path })
    }
  }

  return (
    <span
      className={cn('group/file inline-flex max-w-full items-center rounded-md bg-subtle font-mono text-[11.5px] transition-colors hover:bg-accent', className)}
      data-testid="file-chip"
      data-path={path}
    >
      <button
        type="button"
        onClick={() => void open()}
        title={`Open ${path} in its default app`}
        aria-label={`Open ${path}`}
        className="inline-flex min-w-0 items-center gap-1 rounded-l-md py-px pr-1 pl-1.5 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50"
      >
        {done ? <Check className="size-3 shrink-0 text-final" /> : <FileText className="size-3 shrink-0 text-muted-foreground" />}
        <span className="truncate">{path}</span>
        <span className="sr-only" aria-live="polite">
          {done === 'opened' ? 'Opened' : done === 'copied' ? 'Path copied' : ''}
        </span>
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger
          aria-label={`More actions for ${path}`}
          className="rounded-r-md py-0.5 pr-1 pl-0.5 text-muted-foreground opacity-50 outline-none group-hover/file:opacity-100 hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring/50 data-[state=open]:opacity-100"
        >
          <MoreHorizontal className="size-3" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-40">
          <DropdownMenuItem onSelect={() => void open()}>
            <ExternalLink /> Open
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={reveal}>
            <FolderOpen /> Show in folder
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => void copy()}>
            <Copy /> Copy path
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </span>
  )
}

/**
 * Open was refused or failed: say why in the server's words. A file that would run (409, "this file
 * would run, not open") offers Show in folder instead. Other refusals (outside the workspace, Sutra's
 * own .sutra files) don't: Show in folder is refused for those too.
 */
function openFailed(path: string, err: unknown, reveal: () => void) {
  const name = path.split(/[\\/]/).pop() || path
  const refused = err instanceof ApiError && err.status === 409
  const wouldRun = refused && /would run/i.test(err.detail)
  const missing = err instanceof ApiError && err.status === 404
  toast({
    title: refused ? `Sutra won't open ${name}` : missing ? `${name} isn't there` : `Couldn't open ${name}`,
    // The server's file reasons are fragments ("the file doesn't exist"): show them as sentences.
    detail: errorText(err).replace(/^(the|this) /, (w) => w[0].toUpperCase() + w.slice(1)),
    action: wouldRun ? { label: 'Show in folder', run: reveal } : undefined,
  })
  if (err instanceof ApiError) err.toasted = true
}
