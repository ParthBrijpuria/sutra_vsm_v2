import { Button } from '@/components/ui/button'

// Placeholder screen from the Phase 0 scaffold. The UI thread replaces this.
export default function App() {
  return (
    <main className="flex min-h-svh items-center justify-center bg-background text-foreground">
      <div className="space-y-4 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">Sutra</h1>
        <p className="text-muted-foreground">Scaffold ready.</p>
        <Button>New project</Button>
      </div>
    </main>
  )
}
