// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  api,
  type AgentTrigger,
  type AgentWorkflow,
  type BoardColumn,
  type ProjectServer,
  type TeamAgent,
  type WorkflowStep,
} from '../../api/client'
import { mountPage } from '../../test/dom'
import { LineupDialog, type Lineup } from './LineupDialog'

const agent = (name: string, ...abilities: TeamAgent['abilities']) =>
  ({ id: name.toLowerCase(), name, abilities }) as TeamAgent
const AGENTS = [
  agent('PM'),
  agent('UX'),
  agent('Builder', 'edit_files'),
  agent('Tester', 'run_commands'),
]
const COLUMNS = [
  { id: 'todo', name: 'To do' },
  { id: 'dev', name: 'Dev complete' },
] as BoardColumn[]

const step = (kind: WorkflowStep['kind'], rest: Partial<WorkflowStep> = {}): WorkflowStep => ({
  kind,
  agent_id: null,
  workflow_id: null,
  name: null,
  note: null,
  branches: null,
  ...rest,
})
const saved = (id: string, steps: WorkflowStep[]) =>
  ({ id, name: id, project_id: 'p', steps }) as AgentWorkflow

function show(lineup: Lineup | null = null, workflows: AgentWorkflow[] = []) {
  vi.spyOn(api, 'getProjectServer').mockResolvedValue({ enabled: false } as ProjectServer)
  const create = vi.spyOn(api, 'createAgentWorkflow').mockResolvedValue(saved('New', []))
  const update = vi.spyOn(api, 'updateAgentWorkflow').mockResolvedValue(saved('New', []))
  const trigger = vi.spyOn(api, 'createAgentTrigger').mockResolvedValue({} as AgentTrigger)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LineupDialog
        projectKey="ATL"
        lineup={lineup}
        agents={AGENTS}
        workflows={workflows}
        board={{ columns: COLUMNS, templates: [] }}
        taken={[]}
        announce={() => {}}
        onClose={() => {}}
      />
    </QueryClientProvider>,
    { container: mountPage().app },
  )
  return { create, update, trigger }
}

const tree = () => within(screen.getByRole('group', { name: 'Steps' }))
const panel = () => within(screen.getByRole('region', { name: 'Inside this node' }))
const press = (name: string) => userEvent.click(tree().getByRole('button', { name }))
const put = (name: string) => userEvent.click(panel().getByRole('button', { name }))
const save = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('LineupDialog', () => {
  it('builds branches from one node, and saves only once nothing is empty', async () => {
    const { create } = show()
    expect(tree().getByRole('button', { name: 'Starts by hand' })).toBeTruthy()
    await press('Add a node after this')
    await put('PM')
    await press('Split into parallel nodes')
    await put('UX')
    expect(screen.getByText('1 empty')).toBeTruthy()
    expect(save().disabled).toBe(true)
    await press('Empty')
    await put('Builder')
    await userEvent.type(panel().getByLabelText('Note for this step'), 'On Firefox.')
    await press('Add a node for when all of these are done')
    await put('Human check')
    expect(screen.getByText('Needs a name')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Name'), 'Feature')
    await userEvent.click(save())
    expect(create).toHaveBeenCalledWith('ATL', {
      name: 'Feature',
      steps: [
        { kind: 'agent', agent_id: 'pm', note: null },
        {
          kind: 'parallel',
          branches: [
            [{ kind: 'agent', agent_id: 'ux', note: null }],
            [{ kind: 'agent', agent_id: 'builder', note: 'On Firefox.' }],
          ],
        },
        { kind: 'human' },
      ],
    })
  })

  it('starts by itself from each column that is ticked', async () => {
    const { trigger } = show()
    await put('To do')
    await put('Dev complete')
    await userEvent.click(panel().getByLabelText('Only with a pull request'))
    expect(tree().getByRole('button', { name: 'Card reaches To do +1' })).toBeTruthy()
    await press('Add a node after this')
    await put('PM')
    await userEvent.type(screen.getByLabelText('Name'), 'Feature')
    await userEvent.click(save())
    expect(trigger.mock.calls.map(([, input]) => [input.to_column_id, input.needs_pr])).toEqual([
      ['todo', true],
      ['dev', true],
    ])
  })

  it('opens a saved one, and a removed branch leaves no split behind', async () => {
    const steps = [
      step('parallel', {
        branches: [
          [step('agent', { agent_id: 'builder' })],
          [step('agent', { agent_id: 'tester', note: 'Twice.' })],
        ],
      }),
    ]
    const workflow = saved('Both', steps)
    const { update } = show({ key: 'Both', name: 'Both', workflow, steps, triggers: [] }, [
      workflow,
    ])
    await press('Builder')
    // Both may change files, so this says they take turns.
    expect(panel().getByText(/Takes turns with Tester/)).toBeTruthy()
    await put('Remove this node')
    await userEvent.click(save())
    expect(update).toHaveBeenCalledWith('Both', {
      name: 'Both',
      steps: [{ kind: 'agent', agent_id: 'tester', note: 'Twice.' }],
    })
  })

  it('does not offer a lineup that would end up inside itself', async () => {
    const inner = saved('Inner', [step('agent', { agent_id: 'pm', name: 'PM' })])
    const outer = saved('Outer', [step('workflow', { workflow_id: 'Inner', name: 'Inner' })])
    const other = saved('Other', [step('agent', { agent_id: 'ux', name: 'UX' })])
    show({ key: 'Inner', name: 'Inner', workflow: inner, steps: inner.steps, triggers: [] }, [
      inner,
      outer,
      other,
    ])
    await press('PM')
    expect(panel().getByRole('button', { name: /^Other/ })).toBeTruthy()
    expect(panel().queryByRole('button', { name: /^Outer|^Inner/ })).toBeNull()
  })
})
