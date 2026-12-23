import { ApiError, errorText, toast } from '@/lib/toast'
import type { SutraSource } from './types'

/**
 * What the user was trying to do, for the toast title. Calls not listed here report errors where
 * they're shown (`openFile` raises its own toast, with Show in folder for a file that would run).
 */
const ACTION: Partial<Record<keyof SutraSource, string>> = {
  answerIntake: "Couldn't send your answers",
  decideDesign: "Couldn't send your decision",
  sendFollowUp: "Couldn't send your message",
  reclassifyFollowUp: "Couldn't reclassify the message",
  editChangeRequest: "Couldn't edit the change request",
  removeChangeRequest: "Couldn't withdraw the change request",
  control: "Couldn't change the run",
  decideApproval: "Couldn't send your decision",
  diff: "Couldn't load the diff",
  rollback: "Couldn't roll back",
  openDeliverable: "Couldn't open the deliverable",
  revealDeliverable: "Couldn't show the folder",
  revealFile: "Couldn't show the folder",
  stopDeliverableRun: "Couldn't stop the run",
  report: "Couldn't load the run report",
  retryUnit: "Couldn't retry",
  sendUnitNote: "Couldn't send your note",
  stopUnit: "Couldn't stop the unit",
  deleteLibraryItem: "Couldn't delete the item",
  revealLibraryItem: "Couldn't show the folder",
}

/**
 * Wrap a source so failed user actions raise a toast. The error is still thrown so callers can
 * reset their own state; it's marked so the global handler doesn't report it twice.
 */
export function withToasts<S extends SutraSource>(source: S): S {
  return new Proxy(source, {
    get(target, prop, receiver) {
      const value = Reflect.get(target, prop, receiver)
      const title = ACTION[prop as keyof SutraSource]
      if (typeof value !== 'function' || !title) return value
      return (...args: unknown[]) => {
        let out: unknown
        try {
          out = value.apply(target, args)
        } catch (err) {
          report(title, err)
          throw err
        }
        if (out instanceof Promise)
          return out.catch((err: unknown) => {
            report(title, err)
            throw err
          })
        return out
      }
    },
  })
}

function report(title: string, err: unknown) {
  toast({ title, detail: errorText(err) })
  if (err instanceof ApiError) err.toasted = true
  else if (err && typeof err === 'object') (err as { toasted?: boolean }).toasted = true
}

/** Errors already shown as a toast shouldn't also land in the console as unhandled. */
export function installUnhandledFilter() {
  window.addEventListener('unhandledrejection', (e) => {
    if ((e.reason as { toasted?: boolean } | null)?.toasted) e.preventDefault()
  })
}
