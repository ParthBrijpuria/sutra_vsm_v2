// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { BudgetTable } from './bits'

const b = (cost_usd: number, turns: number, seconds: number) => ({ cost_usd, turns, seconds })

describe('BudgetTable', () => {
  it('says by how much spending passed the budget, also when nothing was allowed', () => {
    const { rerender } = render(<BudgetTable allowed={b(1, 20, 60)} spent={b(1.3, 26, 30)} />)
    expect(screen.getByText('$0.30 over')).toBeInTheDocument()
    expect(screen.getByText('6 over')).toBeInTheDocument()
    expect(screen.getAllByText(/ over$/)).toHaveLength(2)
    rerender(<BudgetTable allowed={b(0, 0, 0)} spent={b(0.5, 0, 0)} />)
    expect(screen.getByText('$0.50 over')).toBeInTheDocument()
  })
  it('shows no reserve that is already spent', () => {
    render(<BudgetTable allowed={b(1, 20, 60)} spent={b(1.3, 18, 30)} reserve={b(0.15, 3, 9)} />)
    expect(screen.getByText('$0.00 · 2 turns')).toBeInTheDocument()
  })
  it('says nothing about a rounding error', () => {
    render(<BudgetTable allowed={b(0.3, 5, 60)} spent={b(0.1 + 0.2, 5, 60)} />)
    expect(screen.queryByText(/ over$/)).toBeNull()
  })
})
