// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { readReuse } from '@/components/intake/shapes'
import { quietStore } from '@/test/helpers'
import { LibraryView } from './library-view'

describe('LibraryView', () => {
  it('lists items with their project and reuse, searches, and deletes after a confirmation', async () => {
    const { source } = quietStore()
    const user = userEvent.setup()
    render(<LibraryView />)
    const all = await screen.findAllByTestId('library-item')
    expect(all[0].textContent).toContain('Orders converter')
    expect(all[0].textContent).toContain('From Monthly orders')
    expect(all[0].textContent).toContain('Reused 2 times')

    await user.click(screen.getByRole('radio', { name: 'Lessons' }))
    expect(screen.getAllByTestId('library-item')).toHaveLength(1)
    await user.click(screen.getByRole('radio', { name: 'All' }))
    await user.type(screen.getByLabelText('Search the library'), 'itinerary')
    await waitFor(() => expect(screen.getAllByTestId('library-item')).toHaveLength(1))

    await user.click(screen.getByRole('button', { name: 'Delete Goa itinerary' }))
    expect((await source.library()).items).toHaveLength(all.length)
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }))
    await screen.findByText('Nothing here matches.')
    expect((await source.library()).items).toHaveLength(all.length - 1)
  })

  it('turns the library off in the settings', async () => {
    const { source } = quietStore()
    render(<LibraryView />)
    await userEvent.click(await screen.findByRole('switch', { name: 'Use the library' }))
    await screen.findByText(/^Off: nothing new is kept/)
    expect(await source.getSettings()).toMatchObject({ library_enabled: false })
  })
})

describe('readReuse', () => {
  it('gives what a design takes, and nothing for older designs', () => {
    const r = { item_id: 'a', why: 'fits', title: 'T', from_project: 'P' }
    expect(readReuse({ reuse: [{ ...r, use: 'adapt' }, { ...r, use: 'ignore' }] })).toEqual([{ ...r, use: 'adapt' }])
    expect(readReuse({ activities: [] })).toEqual([])
    expect(readReuse(null)).toEqual([])
  })
})
