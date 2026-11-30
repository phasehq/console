import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useQuery } from '@apollo/client'
import { GetDashboard } from '@/graphql/queries/getDashboard.gql'
import { GetAgents } from '@/graphql/queries/agents/getAgents.gql'
import { GetAgentConnectionIds } from '@/graphql/queries/agents/getAgentConnectionIds.gql'
import { GetStarted } from '@/components/dashboard/GetStarted'
import type { OrganisationType } from '@/apollo/graphql'

jest.mock('@/graphql/queries/getDashboard.gql', () => ({ GetDashboard: Symbol('GetDashboard') }))
jest.mock('@/graphql/queries/agents/getAgents.gql', () => ({ GetAgents: Symbol('GetAgents') }))
jest.mock('@/graphql/queries/agents/getAgentConnectionIds.gql', () => ({
  GetAgentConnectionIds: Symbol('GetAgentConnectionIds'),
}))
jest.mock('@apollo/client', () => ({
  ...jest.requireActual('@apollo/client'),
  useQuery: jest.fn(),
}))
jest.mock('@/components/dashboard/CliInstallCommands', () => ({ CliInstallCommands: () => null }))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const GUIDE_PERMISSIONS = {
  Apps: ['read'],
  Members: ['read'],
  IntegrationCredentials: ['read'],
}

const organisation = (permissions: Record<string, string[]>) =>
  ({
    id: 'org-1',
    name: 'acme',
    role: {
      permissions: JSON.stringify({
        permissions,
        app_permissions: { Integrations: ['read'] },
        agent_permissions: {},
        global_access: false,
      }),
    },
  }) as unknown as OrganisationType

// An App and a CLI login already exist, so the guide counts as started.
const dashboard = {
  apps: [{ id: 'app-1', name: 'api', sseEnabled: false }],
  userTokens: [{ id: 'token-1' }],
  organisationInvites: [],
  organisationMembers: [{ id: 'member-1' }],
  savedCredentials: [],
  syncs: [],
}

const mockQueries = ({
  agents = [],
  connections = [],
}: {
  agents?: { id: string; lastSeenAt: string | null }[]
  connections?: { id: string }[]
}) =>
  (useQuery as jest.Mock).mockImplementation((query: unknown, options?: { skip?: boolean }) => {
    if (options?.skip) return { data: undefined, loading: false }
    if (query === GetDashboard) return { data: dashboard, loading: false }
    if (query === GetAgents) return { data: { agents }, loading: false }
    if (query === GetAgentConnectionIds) {
      return { data: { agentConnections: connections }, loading: false }
    }
    throw new Error('Unexpected query')
  })

const skipFor = (query: unknown) =>
  (useQuery as jest.Mock).mock.calls.find(([called]) => called === query)?.[1]?.skip

describe('Getting started on Home', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    localStorage.clear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  const render = async (permissions: Record<string, string[]>) =>
    act(async () => root.render(<GetStarted organisation={organisation(permissions)} />))

  // The steps' own titles: each sits in the button that opens the step.
  const stepTitles = () =>
    Array.from(container.querySelectorAll('button h2')).map((h) => h.textContent)

  const hiddenGuideRow = () => container.querySelector('section[aria-label="Getting started"]')

  const link = (text: string) =>
    Array.from(container.querySelectorAll('a')).find((a) => a.textContent === text)

  test('adds an Agent step after the CLI, ticks what is done and links the next thing to do', async () => {
    mockQueries({ agents: [{ id: 'agent-1', lastSeenAt: null }] })

    await render({ ...GUIDE_PERMISSIONS, Agents: ['read'], AgentConnections: ['read'] })

    expect(stepTitles()).toEqual([
      'Create an App',
      'Install and set up the CLI',
      'Set up an AI Agent',
      'Add an Organisation member',
      'Set up an integration',
    ])
    expect(container.textContent).toContain('Done: Create an Agent')
    expect(container.textContent).toContain('To do: Add a Connection for a service it uses')
    expect(container.textContent).toContain('To do: Turn on Phase AI where the tool runs')
    expect(container.textContent).toContain('phase auth --mode token')
    expect(container.textContent).toContain('phase ai enable')
    expect(link('Go to Connections')?.getAttribute('href')).toBe('/acme/agents/connections')
    // The side column of resources is gone: the sidebar's Help menu has the links.
    expect(container.textContent).not.toContain('Resources')
  })

  test('once Phase AI has run for an Agent, the step is done and its commands are gone', async () => {
    mockQueries({
      agents: [{ id: 'agent-1', lastSeenAt: '2026-11-30T09:00:00Z' }],
      connections: [{ id: 'connection-1' }],
    })

    await render({ ...GUIDE_PERMISSIONS, Agents: ['read'], AgentConnections: ['read'] })
    const agentStep = Array.from(container.querySelectorAll('button')).find((button) =>
      button.textContent?.includes('Set up an AI Agent')
    )
    // A finished step starts closed.
    expect(container.textContent).not.toContain('Turn on Phase AI where the tool runs')
    await act(async () => agentStep?.click())

    expect(container.textContent).toContain('Done: Create an Agent')
    expect(container.textContent).toContain('Done: Add a Connection for a service it uses')
    expect(container.textContent).toContain('Done: Turn on Phase AI where the tool runs')
    expect(container.textContent).not.toContain('phase ai enable')
    expect(link('Go to Agents')).toBeUndefined()
  })

  test('a member who cannot see Connections is not asked to add one', async () => {
    mockQueries({})

    await render({ ...GUIDE_PERMISSIONS, Agents: ['read'] })

    expect(skipFor(GetAgentConnectionIds)).toBe(true)
    expect(container.textContent).toContain('To do: Create an Agent')
    expect(container.textContent).not.toContain('Add a Connection')
    expect(link('Go to Agents')?.getAttribute('href')).toBe('/acme/agents/all')
  })

  test('a member who cannot see Agents gets the guide without the Agent step', async () => {
    mockQueries({})

    await render(GUIDE_PERMISSIONS)

    expect(skipFor(GetAgents)).toBe(true)
    expect(skipFor(GetAgentConnectionIds)).toBe(true)
    expect(stepTitles()).not.toContain('Set up an AI Agent')
    expect(stepTitles()).toContain('Create an App')
  })

  test('Hide guide puts the guide away until Show guide, and this browser remembers it', async () => {
    mockQueries({})
    const button = (text: string) =>
      Array.from(container.querySelectorAll('button')).find(
        (candidate) => candidate.textContent?.trim() === text
      )

    await render(GUIDE_PERMISSIONS)
    expect(hiddenGuideRow()).toBeNull()
    await act(async () => button('Hide guide')?.click())

    // Folded into one line: the App and the CLI login are done, members and syncing are not.
    expect(stepTitles()).toEqual([])
    expect(hiddenGuideRow()?.textContent).toContain('Getting started')
    expect(hiddenGuideRow()?.textContent).toContain('2 of 4 steps done')
    expect(localStorage.getItem('hideGettingStartedGuide')).toBe('true')

    // Still hidden on the next visit.
    await act(async () => root.unmount())
    root = createRoot(container)
    await render(GUIDE_PERMISSIONS)
    expect(stepTitles()).toEqual([])
    expect(hiddenGuideRow()?.textContent).toContain('2 of 4 steps done')

    await act(async () => button('Show guide')?.click())

    expect(stepTitles()).toContain('Create an App')
    expect(hiddenGuideRow()).toBeNull()
    expect(button('Hide guide')).toBeDefined()
    expect(localStorage.getItem('hideGettingStartedGuide')).toBeNull()
  })

  test('the hidden guide counts the Agent step once it is fully set up', async () => {
    localStorage.setItem('hideGettingStartedGuide', 'true')
    mockQueries({
      agents: [{ id: 'agent-1', lastSeenAt: '2026-11-30T09:00:00Z' }],
      connections: [{ id: 'connection-1' }],
    })

    await render({ ...GUIDE_PERMISSIONS, Agents: ['read'], AgentConnections: ['read'] })

    expect(hiddenGuideRow()?.textContent).toContain('3 of 5 steps done')
  })

  test('the hidden guide waits for its data before counting', async () => {
    localStorage.setItem('hideGettingStartedGuide', 'true')
    ;(useQuery as jest.Mock).mockReturnValue({ data: undefined, loading: true })

    await render(GUIDE_PERMISSIONS)

    expect(hiddenGuideRow()?.textContent).toContain('Getting started')
    expect(hiddenGuideRow()?.textContent).not.toContain('steps done')
  })
})
