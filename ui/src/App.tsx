import { cn } from '@/lib/utils'
import { useEffect } from 'react'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Sidebar } from '@/components/shell/sidebar'
import { navigate, useRoute } from '@/hooks/use-route'
import { getStore } from '@/store/store'
import { ProjectView } from '@/components/project/project-view'
import { HomeView } from '@/components/shell/home'
import { NewProjectView } from '@/components/intake/new-project'
import { LibraryView } from '@/components/library/library-view'
import { SettingsView } from '@/components/settings/settings-view'
import { ConnectionStrip } from '@/components/shell/connection-strip'
import { Toaster } from '@/components/common/toaster'
import { preloadVsm } from '@/components/vsm/lazy'
import { SetupScreen, UpdateBanner, useSetupGate } from '@/components/shell/app-status'

export default function App() {
  const route = useRoute()
  const setup = useSetupGate()

  useEffect(() => {
    const store = getStore()
    void store.refreshProjects()
    store.startPolling()
    // Fetch the graph chunk while the user reads the sidebar.
    const idle = window.requestIdleCallback ?? ((f: () => void) => setTimeout(f, 200))
    idle(() => preloadVsm())
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('input, textarea, [contenteditable=true], [role=dialog]')) return
      if (e.key === 'n' && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault()
        navigate({ name: 'new' })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Claude isn't installed or logged in: say so first, calmly; the user may still go on.
  if (setup.show) return <SetupScreen onContinue={setup.dismiss} />

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-full bg-background">
        <Sidebar route={route} />
        <main className={cn('relative flex min-w-0 flex-1 flex-col', route.name === 'home' && 'max-md:hidden')}>
          <ConnectionStrip />
          <UpdateBanner />
          {route.name === 'project' && <ProjectView key={route.projectId} route={route} />}
          {route.name === 'home' && <HomeView />}
          {route.name === 'new' && <NewProjectView />}
          {route.name === 'settings' && <SettingsView />}
          {route.name === 'library' && <LibraryView />}
        </main>
      </div>
      <Toaster />
    </TooltipProvider>
  )
}
