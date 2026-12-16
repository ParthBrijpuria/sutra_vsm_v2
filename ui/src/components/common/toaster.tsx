import { useSyncExternalStore } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { CircleAlert, Info, X } from 'lucide-react'
import { dismiss, toastStore } from '@/lib/toast'
import { cn } from '@/lib/utils'

export function Toaster() {
  const toasts = useSyncExternalStore(toastStore.subscribe, toastStore.get)
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-[100] flex w-[360px] flex-col gap-2" role="region" aria-label="Notifications">
      <AnimatePresence initial={false}>
        {toasts.map((t) => (
          <motion.div
            key={t.id}
            layout
            initial={{ opacity: 0, y: 12, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, x: 24, transition: { duration: 0.15 } }}
            transition={{ duration: 0.22, ease: [0.2, 0.8, 0.2, 1] }}
            role={t.tone === 'error' ? 'alert' : 'status'}
            className="pointer-events-auto flex items-start gap-2.5 rounded-xl border bg-panel/95 py-2.5 pr-2 pl-3 shadow-[0_12px_40px_-16px_rgb(0_0_0/0.4)] backdrop-blur"
          >
            {t.tone === 'error' ? <CircleAlert className="mt-0.5 size-4 shrink-0 text-failed" /> : <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" />}
            <div className="min-w-0 flex-1">
              <div className={cn('text-[13px] font-medium')}>{t.title}</div>
              {t.detail && <div className="mt-0.5 text-[12px] leading-relaxed break-words text-muted-foreground">{t.detail}</div>}
              {t.action && (
                <button
                  type="button"
                  className="mt-1.5 rounded-md border px-2 py-0.5 text-[12px] font-medium hover:bg-accent"
                  onClick={() => {
                    t.action!.run()
                    dismiss(t.id)
                  }}
                >
                  {t.action.label}
                </button>
              )}
            </div>
            <button type="button" onClick={() => dismiss(t.id)} className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground" aria-label="Dismiss">
              <X className="size-3.5" />
            </button>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  )
}
