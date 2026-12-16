import { Suspense, lazy, type ComponentProps } from 'react'
import { cn } from '@/lib/utils'

// React Flow and the VSM view load in their own chunk (ELK in another, for the mini-map).
const load = () => import('./vsm-view')
const View = lazy(() => load().then((m) => ({ default: m.VsmView })))

/** Start fetching the view's chunk before it's needed (called once the app is idle). */
export const preloadVsm = () => void load()

type Props = ComponentProps<(typeof import('./vsm-view'))['VsmView']>

/** The VSM view, loaded on demand. The placeholder is the empty canvas, so nothing jumps. */
export function VsmView(props: Props) {
  return (
    <Suspense fallback={<div className={cn('sutra-graph h-full w-full', props.className)} aria-busy="true" />}>
      <View {...props} />
    </Suspense>
  )
}
