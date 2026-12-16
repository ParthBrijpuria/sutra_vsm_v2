import { AnimatePresence, motion } from 'motion/react'
import { LoaderCircle } from 'lucide-react'
import { useConnection } from '@/store/store'

/** A slim strip at the top of the app while the backend is unreachable. Clears itself on reconnect. */
export function ConnectionStrip() {
  const c = useConnection()
  return (
    <AnimatePresence>
      {c !== 'ok' && (
        <motion.div
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="overflow-hidden"
          role="status"
          data-testid="connection-strip"
        >
          <div className="flex h-8 items-center justify-center gap-2 border-b bg-blocked/10 text-[12px] text-blocked">
            <LoaderCircle className="size-3.5 animate-spin" />
            {c === 'down' ? "Can't reach Sutra. Retrying… Your projects are safe; they pick up where they left off." : 'Reconnecting to the live stream…'}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
