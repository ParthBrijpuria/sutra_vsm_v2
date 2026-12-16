import { Suspense, lazy, type ComponentProps } from 'react'
import { cn } from '@/lib/utils'

// React Flow and the graph code load in their own chunk (ELK in another, on first layout).
const load = () => import('./org-graph')
const Graph = lazy(() => load().then((m) => ({ default: m.OrgGraph })))

/** Start fetching the graph chunk before it's needed (called once the app is idle). */
export const preloadGraph = () => void load()

type Props = ComponentProps<(typeof import('./org-graph'))['OrgGraph']>

/** The organisation graph, loaded on demand. The placeholder is the empty canvas, so nothing jumps. */
export function OrgGraph(props: Props) {
  return (
    <Suspense fallback={<div className={cn('sutra-graph h-full w-full', props.className)} aria-busy="true" />}>
      <Graph {...props} />
    </Suspense>
  )
}
