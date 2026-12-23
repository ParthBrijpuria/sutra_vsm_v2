import type { LibraryItem } from './types'

/** Made-up library items for mock mode (the Library page, tests and screenshots). */
const item = (x: Partial<LibraryItem> & Pick<LibraryItem, 'id' | 'kind' | 'title' | 'what' | 'project_name' | 'goal'>, daysAgo: number): LibraryItem => ({
  project_id: `p-${x.project_name.toLowerCase().replace(/\W+/g, '-')}`,
  updated_at: new Date(Date.now() - daysAgo * 86_400_000).toISOString(),
  reused: x.reused_by?.length ?? 0,
  reused_by: [],
  data: {},
  ...x,
})

const orders = { project_name: 'Monthly orders', goal: 'Convert the monthly orders CSV into JSON for the warehouse' }
const trip = { project_name: 'Goa trip plan', goal: 'Plan a five day trip to Goa for four people on a small budget' }

export const MOCK_LIBRARY: LibraryItem[] = [
  item({ id: 'lib-a1', kind: 'artifact', title: 'Orders converter', what: 'Turns the monthly orders CSV into JSON, one object per order', ...orders, reused_by: ['December orders', 'Returns export'],
    data: { run_command: 'python output/convert.py orders.csv orders.json', files: [{ path: 'output/convert.py', size: 4210 }, { path: 'output/README.md', size: 880 }], skipped: ['output/.env: left out by name'] } }, 2),
  item({ id: 'lib-m1', kind: 'method', title: 'How “Monthly orders” was done', what: 'One unit did it all; $0.42, 6 min, 1 rework; 1 script kept', ...orders, reused_by: ['December orders'],
    data: { models: { s4: 'opus', s3: 'sonnet', leaf: 'sonnet' }, scripts: [{ path: 'scripts/convert.py', usage: 'python convert.py IN.csv OUT.json' }], files: [{ path: 'scripts/convert.py', size: 4210 }] } }, 2),
  item({ id: 'lib-l1', kind: 'lesson', title: 'What “Monthly orders” taught', what: '1 criterion failed an audit first: Every row is kept; 1 answer changed the plan', ...orders,
    data: { criteria: [{ criterion: 'Every row is kept', times: 2, saw: '99 of 100 rows in the JSON', fixed_by: 'The last row is now read without a trailing newline' }], answers: [{ question: 'Which separator does the CSV use?', answer: 'Semicolon' }] } }, 2),
  item({ id: 'lib-a2', kind: 'artifact', title: 'Goa itinerary', what: 'Day by day plan with costs per person', ...trip, data: { files: [{ path: 'output/itinerary.md', size: 9120 }] } }, 9),
  item({ id: 'lib-m2', kind: 'method', title: 'How “Goa trip plan” was done', what: '3 units (Stays, Food and beaches, Transport), split by geography; $1.85, 21 min, 0 reworks', ...trip, data: { models: { s4: 'opus', s3: 'sonnet', leaf: 'sonnet' }, scripts: [] } }, 9),
]
