import { LayoutGroup, motion, AnimatePresence } from 'motion/react'
import { Library, Moon, Plus, Settings2, Sun, Monitor } from 'lucide-react'
import { cn } from '@/lib/utils'
import { href, type Route } from '@/hooks/use-route'
import { useTheme, type ThemePref } from '@/hooks/use-theme'
import { type SidebarItem, type SidebarSection, useSidebar } from '@/store/store'
import { Logo } from './logo'
import { Kbd } from '@/components/ui/kbd'
import { PlaybackBadge } from './playback'
import { VersionTag } from './app-status'

const SECTIONS: { key: SidebarSection; label: string }[] = [
  { key: 'approval', label: 'Needs your approval' },
  { key: 'running', label: 'Running' },
  { key: 'ready', label: 'Ready' },
  { key: 'failed', label: 'Failed' },
]

export function Sidebar({ route }: { route: Route }) {
  const items = useSidebar()
  const activeId = route.name === 'project' ? route.projectId : null
  const grouped = SECTIONS.map((s) => ({
    ...s,
    items: items
      .filter((i) => i.section === s.key)
      .sort((a, b) => (b.lastTs ?? '').localeCompare(a.lastTs ?? '')),
  }))

  return (
    <aside
      className={cn(
        'flex h-full w-64 shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground',
        // Phone width: the sidebar is the home screen, and steps aside for everything else.
        route.name === 'home' ? 'max-md:w-full max-md:border-r-0' : 'max-md:hidden',
      )}
    >
      <div className="flex h-12 items-center gap-2 px-4">
        <Logo className="size-6" />
        <span className="text-[15px] font-semibold tracking-tight">Sutra</span>
      </div>

      <div className="px-3 pb-2">
        <a
          href={href({ name: 'new' })}
          className={cn(
            'group flex h-8 items-center gap-2 rounded-lg border border-sidebar-border bg-background px-2.5 text-[13px] font-medium shadow-xs transition-colors hover:bg-accent',
            route.name === 'new' && 'bg-accent',
          )}
        >
          <Plus className="size-3.5 text-muted-foreground transition-transform group-hover:rotate-90" />
          New project
          <Kbd className="ml-auto">N</Kbd>
        </a>
      </div>

      <nav className="scrollbar-thin flex-1 overflow-y-auto px-2 pb-4" aria-label="Projects">
        <LayoutGroup>
          {grouped.map((g) => (
            <AnimatePresence key={g.key} initial={false}>
              {g.items.length > 0 && (
                <motion.section
                  layout="position"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.2 }}
                  className="mt-4 first:mt-2"
                  aria-label={g.label}
                  data-section={g.key}
                >
                  <h2 className="flex items-center gap-2 px-2 pb-1 text-[11.5px] font-medium text-muted-foreground">
                    {g.label}
                    {g.key === 'approval' && (
                      <span className="tabular rounded-full bg-blocked/15 px-1.5 text-[10.5px] font-semibold text-blocked">
                        {g.items.reduce((n, i) => n + i.pending, 0)}
                      </span>
                    )}
                  </h2>
                  <ul className="space-y-px">
                    {g.items.map((item) => (
                      <ProjectLink key={item.id} item={item} active={item.id === activeId} />
                    ))}
                  </ul>
                </motion.section>
              )}
            </AnimatePresence>
          ))}
        </LayoutGroup>
        {items.length === 0 && (
          <p className="px-3 pt-6 text-[13px] leading-relaxed text-muted-foreground">
            No projects yet. Start one and Sutra will design an organisation for it.
          </p>
        )}
      </nav>

      <div className="flex items-center gap-1 border-t border-sidebar-border px-2 py-2">
        <a
          href={href({ name: 'settings' })}
          className={cn(
            'flex h-8 items-center gap-2 rounded-md px-2 text-[13px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground',
            route.name === 'settings' && 'bg-accent text-foreground',
          )}
        >
          <Settings2 className="size-4" />
          Settings
        </a>
        <a
          href={href({ name: 'library' })}
          className={cn(
            'flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground',
            route.name === 'library' && 'bg-accent text-foreground',
          )}
          aria-label="Library"
          title="Library: work kept from earlier projects"
        >
          <Library className="size-4" />
        </a>
        <div className="ml-auto flex items-center gap-1">
          <VersionTag />
          <PlaybackBadge />
          <ThemeSwitch />
        </div>
      </div>
    </aside>
  )
}

function ProjectLink({ item, active }: { item: SidebarItem; active: boolean }) {
  return (
    <motion.li layout="position" layoutId={`side-${item.id}`} transition={{ type: 'spring', stiffness: 500, damping: 40 }}>
      <a
        href={href({ name: 'project', projectId: item.id, unitId: null, view: null })}
        className={cn(
          'group flex h-8 items-center gap-2.5 rounded-md px-2 text-[13px] transition-colors',
          active ? 'bg-sidebar-accent font-medium text-foreground' : 'text-sidebar-foreground/80 hover:bg-sidebar-accent/60',
        )}
        aria-current={active ? 'page' : undefined}
        title={item.goal}
      >
        <StatusDot item={item} />
        <span className="min-w-0 flex-1 truncate">{item.name}</span>
        {item.pending > 0 && (
          <span className="tabular flex size-4.5 items-center justify-center rounded-full bg-blocked text-[10px] font-semibold text-white dark:text-black">
            {item.pending}
          </span>
        )}
      </a>
    </motion.li>
  )
}

function StatusDot({ item }: { item: SidebarItem }) {
  const color =
    item.section === 'approval'
      ? 'bg-blocked'
      : item.status === 'failed'
        ? 'bg-failed'
        : item.status === 'ready'
          ? 'bg-final'
          : item.status === 'intake'
            ? 'bg-faint'
            : 'bg-working'
  const live = item.activeUnits > 0
  return (
    <span className="relative flex size-2 shrink-0 items-center justify-center">
      {live && <span className={cn('absolute inline-flex size-full animate-ping rounded-full opacity-50', color)} />}
      <span className={cn('relative inline-flex size-2 rounded-full', color)} />
    </span>
  )
}

const THEME_NEXT: Record<ThemePref, ThemePref> = { system: 'light', light: 'dark', dark: 'system' }

function ThemeSwitch() {
  const { pref, setTheme } = useTheme()
  const Icon = pref === 'system' ? Monitor : pref === 'light' ? Sun : Moon
  return (
    <button
      type="button"
      onClick={() => setTheme(THEME_NEXT[pref])}
      className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
      aria-label={`Theme: ${pref}. Switch to ${THEME_NEXT[pref]}`}
      title={`Theme: ${pref}`}
    >
      <Icon className="size-4" />
    </button>
  )
}
