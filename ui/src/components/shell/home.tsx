import { useEffect } from 'react'
import { motion } from 'motion/react'
import { ArrowRight } from 'lucide-react'
import { href, navigate } from '@/hooks/use-route'
import { useConnection, useStore, useSidebar } from '@/store/store'
import { Logo } from './logo'

/** With no project selected, open the one that most needs attention; with none at all, say how to start. */
export function HomeView() {
  const items = useSidebar()
  const loaded = useStore((s) => s.source.kind === 'mock' || Object.keys(s.summaries).length > 0 || !s.serverDown)
  const conn = useConnection()
  const first = [...items].sort((a, b) => order(a.section) - order(b.section))[0]
  useEffect(() => {
    if (first) navigate({ name: 'project', projectId: first.id, unitId: null, view: null })
  }, [first])
  if (first || !loaded || conn === 'down') return null
  return (
    <div className="flex flex-1 items-center justify-center p-8" data-testid="welcome">
      <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.35 }} className="max-w-[440px] space-y-5 text-center">
        <Logo className="mx-auto size-9 text-muted-foreground" />
        <div className="space-y-2">
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">Start your first project</h1>
          <p className="text-[13.5px] leading-relaxed text-muted-foreground">
            Describe a goal. Sutra asks a few questions, proposes an organisation of units to do the work, and waits for your approval before anything runs.
          </p>
        </div>
        <a href={href({ name: 'new' })} className="inline-flex h-9 items-center gap-2 rounded-lg bg-foreground px-4 text-[13px] font-medium text-background transition-opacity hover:opacity-90">
          New project <ArrowRight className="size-3.5" />
        </a>
        <p className="text-[11.5px] text-faint">or press N</p>
      </motion.div>
    </div>
  )
}

const order = (s: string) => ['approval', 'running', 'ready', 'failed'].indexOf(s)
