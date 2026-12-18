import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { ArrowUpCircle, Check, Copy, ExternalLink, LoaderCircle, RefreshCw, X } from 'lucide-react'
import { getStore } from '@/store/store'
import { Button } from '@/components/ui/button'
import { Markdown } from '@/lib/mini-md'
import { Logo } from './logo'
import type { AppVersion, SetupStatus, UpdateStatus } from '@/source/types'

/**
 * Packaging (docs/packaging.md): the setup check, the update notice and the version, fetched once per
 * page load into a tiny shared store. Every fetch is quiet on failure: an older server simply shows none
 * of this.
 */
interface AppStatus {
  version: AppVersion | null
  setup: SetupStatus | null
  update: UpdateStatus | null
  checking: boolean
}

let status: AppStatus = { version: null, setup: null, update: null, checking: false }
let started = false
const listeners = new Set<() => void>()
const set = (patch: Partial<AppStatus>) => {
  status = { ...status, ...patch }
  listeners.forEach((l) => l())
}

async function checkSetup() {
  set({ checking: true })
  const setup = await getStore().source.setupStatus().catch(() => null)
  set({ setup, checking: false })
}

function start() {
  if (started) return
  started = true
  const src = getStore().source
  src.appVersion().then((version) => set({ version }), () => {})
  src.updateStatus().then((update) => set({ update }), () => {})
  void checkSetup()
}

export function useAppStatus(): AppStatus {
  useEffect(start, [])
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => {
        listeners.delete(l)
      }
    },
    () => status,
  )
}

const CONTINUE_KEY = 'sutra.setup-continue'

/** True while the setup screen should cover the app: Claude isn't ready and the user hasn't chosen to go on. */
export function useSetupGate(): { show: boolean; dismiss: () => void } {
  const { setup } = useAppStatus()
  const [skipped, setSkipped] = useState(() => sessionStorage.getItem(CONTINUE_KEY) === '1')
  const dismiss = useCallback(() => {
    sessionStorage.setItem(CONTINUE_KEY, '1')
    setSkipped(true)
  }, [])
  return { show: !!setup && !setup.ready && !skipped, dismiss }
}

/** A calm full-page card: what's missing, the steps the server gave, Check again, and Continue anyway. */
export function SetupScreen({ onContinue }: { onContinue: () => void }) {
  const { setup, checking } = useAppStatus()
  if (!setup) return null
  const what = !setup.claude_installed ? "Claude Code isn't installed yet" : setup.logged_in === false ? "Claude Code isn't logged in" : "Claude Code isn't ready yet"
  return (
    <div className="flex h-full items-center justify-center overflow-auto bg-background p-6" data-testid="setup-screen">
      <div className="w-full max-w-[460px] rounded-2xl border bg-card p-7 shadow-sm">
        <Logo className="size-9" />
        <h1 className="mt-5 text-[19px] font-semibold tracking-tight">One step before you start</h1>
        <p className="mt-1.5 text-[13.5px] leading-relaxed text-muted-foreground">
          Sutra runs its agents through Claude Code on this computer, with your own Claude account. {what}.
        </p>
        {setup.claude_version && (
          <p className="tabular mt-1 text-[11.5px] text-faint">Found Claude Code {setup.claude_version.replace(/\s*\(Claude Code\)\s*$/i, '')}</p>
        )}
        {setup.steps.length > 0 && (
          <ol className="mt-5 space-y-2.5" data-testid="setup-steps">
            {setup.steps.map((s, i) => (
              <li key={i} className="flex gap-3 text-[13px] leading-relaxed">
                <span className="tabular mt-px flex size-5 shrink-0 items-center justify-center rounded-full bg-muted text-[11px] font-medium text-muted-foreground">{i + 1}</span>
                <Markdown text={stepMarkdown(s)} className="min-w-0 flex-1 [&_code]:whitespace-nowrap" />
              </li>
            ))}
          </ol>
        )}
        {/* A server started before the install keeps its old PATH, so Check again can't see the new claude. */}
        {!setup.claude_installed && (
          <p className="mt-4 text-[12px] leading-relaxed text-muted-foreground [&_code]:whitespace-nowrap" data-testid="setup-restart-hint">
            Just installed it? Restart Sutra VSM (<code className="rounded bg-muted px-1 py-px font-mono text-[11.5px]">Ctrl+C</code> in its terminal, then run <code className="rounded bg-muted px-1 py-px font-mono text-[11.5px]">sutra-vsm</code> again) and check again.
          </p>
        )}
        <div className="mt-7 flex items-center gap-2">
          <Button onClick={() => void checkSetup()} disabled={checking} data-testid="setup-check">
            {checking ? <LoaderCircle className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
            Check again
          </Button>
          <Button variant="ghost" className="text-muted-foreground" onClick={onContinue} data-testid="setup-continue">
            Continue anyway
          </Button>
        </div>
      </div>
    </div>
  )
}

/**
 * The server sets commands off with two spaces ("run  claude  in PowerShell"), not backticks: show those
 * parts as code, and slash commands ("type /exit") too. A step that already has backticks is left as it is.
 */
function stepMarkdown(step: string): string {
  if (step.includes('`')) return step
  return step
    .split(/ {2,}/)
    .map((part, i) => (i % 2 ? `\`${part.trim()}\`` : part.replace(/(^|\s)(\/[a-z][\w-]*)/gi, '$1`$2`')))
    .join(' ')
}

const DISMISS_KEY = 'sutra.update-dismissed'

/** A slim notice when a newer release exists. Dismissing hides that version only. */
export function UpdateBanner() {
  const { update } = useAppStatus()
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(DISMISS_KEY))
  const [copied, setCopied] = useState(false)
  if (!update?.newer || !update.latest || dismissed === update.latest) return null
  const copy = async () => {
    if (!update.upgrade_command) return
    await navigator.clipboard.writeText(update.upgrade_command).catch(() => {})
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1.5 border-b bg-muted/40 px-4 py-1.5 text-[12.5px]" role="status" data-testid="update-banner">
      <ArrowUpCircle className="size-4 shrink-0 text-working" />
      <span className="font-medium">Sutra VSM {update.latest} is available</span>
      {update.upgrade_command && (
        <span className="flex min-w-0 max-w-full items-center rounded-md border bg-background pl-2.5">
          <code className="min-w-0 truncate py-1 font-mono text-[11.5px] text-muted-foreground" title={update.upgrade_command}>
            {update.upgrade_command}
          </code>
          <button type="button" onClick={copy} className="ml-1 flex shrink-0 items-center gap-1 border-l px-2 py-1 text-[11.5px] text-muted-foreground hover:text-foreground" aria-label="Copy the upgrade command" data-testid="update-copy">
            {copied ? <Check className="size-3.5 text-final" /> : <Copy className="size-3.5" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </span>
      )}
      {update.release_url && (
        <a href={update.release_url} target="_blank" rel="noreferrer" className="flex items-center gap-1 text-muted-foreground hover:text-foreground hover:underline">
          What's new <ExternalLink className="size-3" />
        </a>
      )}
      <button
        type="button"
        className="ml-auto rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
        onClick={() => {
          localStorage.setItem(DISMISS_KEY, update.latest!)
          setDismissed(update.latest)
        }}
        aria-label="Dismiss"
        data-testid="update-dismiss"
      >
        <X className="size-3.5" />
      </button>
    </div>
  )
}

/** "v0.1.0", small and muted, for the sidebar footer. */
export function VersionTag() {
  const { version } = useAppStatus()
  if (!version?.version) return null
  return (
    <span className="tabular text-[11px] text-faint" data-testid="app-version" title={`Sutra VSM ${version.version}`}>
      v{version.version}
    </span>
  )
}
