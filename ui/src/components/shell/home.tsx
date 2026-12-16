import { useEffect } from 'react'
import { navigate } from '@/hooks/use-route'
import { useSidebar } from '@/store/store'

/** With no project selected, open the one that most needs attention. */
export function HomeView() {
  const items = useSidebar()
  const first = [...items].sort((a, b) => order(a.section) - order(b.section))[0]
  useEffect(() => {
    if (first) navigate({ name: 'project', projectId: first.id, unitId: null, view: null })
  }, [first])
  return null
}

const order = (s: string) => ['approval', 'running', 'ready', 'failed'].indexOf(s)
