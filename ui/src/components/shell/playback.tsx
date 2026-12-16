import { Gauge } from 'lucide-react'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { MockSource } from '@/source/mock'
import { getStore, useStore } from '@/store/store'

export const SPEEDS = [0.5, 1, 2, 4, 8, 20]

export function useMock(): MockSource | null {
  return useStore((s) => (s.source instanceof MockSource ? s.source : null))
}

/** Mock event source controls: playback speed and whether playback waits for your answers. */
export function PlaybackBadge() {
  const mock = useMock()
  const speed = useStore((s) => (s.source instanceof MockSource ? s.source.speed : 1))
  const wait = useStore((s) => (s.source instanceof MockSource ? s.source.waitForUser : true))
  if (!mock) return null
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className="flex h-8 items-center gap-1.5 rounded-md px-2 text-[12px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        aria-label="Playback"
      >
        <Gauge className="size-3.5" />
        <span className="tabular">{speed}×</span>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" side="top" className="w-60">
        <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
          Mock event source · recorded projects
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuLabel className="text-xs">Playback speed</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={String(speed)} onValueChange={(v) => mock.setSpeed(Number(v))}>
          {SPEEDS.map((s) => (
            <DropdownMenuRadioItem key={s} value={String(s)} className="tabular">
              {s}×
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuCheckboxItem checked={wait} onCheckedChange={(v) => mock.setWaitForUser(!!v)}>
          <span className="flex flex-col">
            <span>Wait for my answers and approvals</span>
            <span className="text-[11px] text-muted-foreground">In the report demo and new projects. The others play through.</span>
          </span>
        </DropdownMenuCheckboxItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function restartProject(id: string) {
  const store = getStore()
  if (store.source instanceof MockSource) {
    store.source.restart(id)
    store.reset(id)
  }
}
