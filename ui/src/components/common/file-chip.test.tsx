// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { quietStore } from '@/test/helpers'
import { dismiss, toastStore } from '@/lib/toast'
import { Toaster } from './toaster'
import { FileChip } from './file-chip'

const flush = () => act(() => new Promise((r) => setTimeout(r, 0)))

afterEach(() => {
  for (const t of toastStore.get()) dismiss(t.id)
})

describe('File chip', () => {
  it('opens on click, and offers Show in folder and Copy path from its menu', async () => {
    const { source } = quietStore()
    const user = userEvent.setup()
    render(<FileChip projectId="p-small" unitId="u-root" path="output/report.md" />)

    await user.click(screen.getByRole('button', { name: 'Open output/report.md' }))
    expect(source.fileCalls.at(-1)).toEqual({ action: 'open', projectId: 'p-small', path: 'output/report.md', unitId: 'u-root' })
    await flush()
    expect(screen.getByText('Opened')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions for output/report.md' }))
    await user.click(await screen.findByRole('menuitem', { name: /Show in folder/ }))
    expect(source.fileCalls.at(-1)).toEqual({ action: 'reveal', projectId: 'p-small', path: 'output/report.md', unitId: 'u-root' })

    await user.click(screen.getByRole('button', { name: 'More actions for output/report.md' }))
    await user.click(await screen.findByRole('menuitem', { name: /Copy path/ }))
    expect(await navigator.clipboard.readText()).toBe('output/report.md')
  })

  it("shows the server's reason for a file that would run, with Show in folder", async () => {
    const { source } = quietStore()
    const user = userEvent.setup()
    render(
      <>
        <FileChip projectId="p-small" unitId="u-root" path="output/build.sh" />
        <Toaster />
      </>,
    )
    await user.click(screen.getByRole('button', { name: 'Open output/build.sh' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent("Sutra won't open build.sh")
    expect(alert).toHaveTextContent('This file would run, not open')
    expect(source.fileCalls).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Show in folder' }))
    expect(source.fileCalls).toEqual([{ action: 'reveal', projectId: 'p-small', path: 'output/build.sh', unitId: 'u-root' }])
  })

  it('offers no Show in folder for a path outside the workspace', async () => {
    quietStore()
    const user = userEvent.setup()
    render(
      <>
        <FileChip projectId="p-small" path="../secrets.txt" />
        <Toaster />
      </>,
    )
    await user.click(screen.getByRole('button', { name: 'Open ../secrets.txt' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('outside the workspace')
    expect(screen.queryByRole('button', { name: 'Show in folder' })).toBeNull()
  })
})
