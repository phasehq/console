import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useQuery } from '@apollo/client'
import { GetDashboard } from '@/graphql/queries/getDashboard.gql'
import { GetAgents } from '@/graphql/queries/agents/getAgents.gql'
import { GetStarted } from '@/components/dashboard/GetStarted'
import {
  PHASE_AI_TRY_PROMPT,
  PHASE_CANARY,
  PHASE_CANARY_PROMPT,
} from '@/components/dashboard/HarnessRunTabs'
import type { OrganisationType } from '@/apollo/graphql'

jest.mock('@/graphql/queries/getDashboard.gql', () => ({ GetDashboard: Symbol('GetDashboard') }))
jest.mock('@/graphql/queries/agents/getAgents.gql', () => ({ GetAgents: Symbol('GetAgents') }))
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
const WITH_AGENTS = { ...GUIDE_PERMISSIONS, Agents: ['read'] }

const organisation = (
  permissions: Record<string, string[]>,
  appPermissions: Record<string, string[]> = { Integrations: ['read'] }
) =>
  ({
    id: 'org-1',
    name: 'acme',
    role: {
      permissions: JSON.stringify({
        permissions,
        app_permissions: appPermissions,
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

type TestAgent = {
  id: string
  name: string
  status: string
  lastSeenAt: string | null
  createdAt: string
  viewerWorkflowIds: string[]
  workflows: { id: string; name: string; createdAt: string }[]
}

const agent = (overrides: Partial<TestAgent> = {}): TestAgent => ({
  id: 'agent-1',
  name: 'deploy-bot',
  status: 'ACTIVE',
  lastSeenAt: null,
  createdAt: '2026-11-29T09:00:00Z',
  viewerWorkflowIds: ['workflow-1'],
  workflows: [{ id: 'workflow-1', name: 'Default', createdAt: '2026-11-29T09:00:00Z' }],
  ...overrides,
})

const mockQueries = (agents: TestAgent[] = []) =>
  (useQuery as jest.Mock).mockImplementation((query: unknown, options?: { skip?: boolean }) => {
    if (options?.skip) return { data: undefined, loading: false }
    if (query === GetDashboard) return { data: dashboard, loading: false }
    if (query === GetAgents) return { data: { agents }, loading: false }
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

  const render = async (
    permissions: Record<string, string[]>,
    appPermissions?: Record<string, string[]>
  ) =>
    act(async () =>
      root.render(<GetStarted organisation={organisation(permissions, appPermissions)} />)
    )

  const linkTargets = () =>
    Array.from(container.querySelectorAll('a')).map((link) => link.getAttribute('href'))

  // The steps' own titles: each sits in the button that opens the step.
  const stepTitles = () =>
    Array.from(container.querySelectorAll('button h2')).map((h) => h.textContent)

  const hiddenGuideRow = () => container.querySelector('section[aria-label="Getting started"]')

  const button = (text: string) =>
    Array.from(container.querySelectorAll('button')).find(
      (candidate) => candidate.textContent?.trim() === text
    )

  const openTab = async (name: string) => {
    const tab = Array.from(container.querySelectorAll('[role="tab"]')).find(
      (candidate) => candidate.textContent === name
    ) as HTMLElement | undefined
    expect(tab).toBeDefined()
    await act(async () => {
      tab?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      tab?.click()
    })
  }

  const tabNames = (label: string) =>
    Array.from(
      container.querySelectorAll(`[role="tablist"][aria-label="${label}"] [role="tab"]`)
    ).map((tab) => tab.textContent)

  test('the CLI comes first, and it turns on Phase AI for the AI tool picked', async () => {
    mockQueries([agent()])

    await render(WITH_AGENTS)

    expect(stepTitles()).toEqual([
      'Install and set up the CLI',
      'Create an App',
      'Add an Organisation member',
      'Set up an integration',
    ])
    const text = container.textContent
    expect(text).toContain('Done: Install the Phase CLI')
    expect(text).toContain('Done: Authenticate')
    // The command names the tool and nothing else: no Workflow is filled in.
    expect(text).toContain('phase ai enable --harness claude-code')
    expect(text).not.toContain('--workflow')
    expect(text).not.toContain('Runs as you')
    expect(text).toContain('Then open Claude Code (desktop or CLI) and try:')
    expect(text).not.toContain('Resources')
  })

  test('the first thing to try is the Phase canary, then a Connection', async () => {
    mockQueries([agent()])
    await render(WITH_AGENTS)

    expect(tabNames('What to try')).toEqual(['App secrets', 'Connections'])
    expect(container.textContent).toContain(PHASE_CANARY_PROMPT)
    expect(container.textContent).toContain('If it comes back unchanged')
    expect(container.textContent).not.toContain(PHASE_AI_TRY_PROMPT)

    await openTab('Connections')
    expect(container.textContent).toContain(PHASE_AI_TRY_PROMPT)
    expect(container.textContent).not.toContain(PHASE_CANARY)
  })

  test('each place Claude Code runs has its own tab: desktop, CLI and CLI remote', async () => {
    mockQueries([agent()])
    await render(WITH_AGENTS)

    expect(tabNames('Where Claude Code runs')).toEqual([
      'Claude desktop',
      'Claude CLI',
      'Claude CLI remote',
    ])
    expect(container.textContent).toContain('phase up')
    expect(container.textContent).not.toContain('phase ai run')
    expect(container.textContent).not.toContain('Whole machine')

    await openTab('Claude CLI')
    expect(container.textContent).toContain('phase ai run -- claude')
    expect(container.textContent).not.toContain('remote-control')

    await openTab('Claude CLI remote')
    expect(container.textContent).toContain('phase ai run -- claude remote-control')
  })

  test('each AI tool has its own tab, with only the places that tool runs', async () => {
    mockQueries([agent()])
    await render(WITH_AGENTS)

    await openTab('Codex')
    expect(container.textContent).toContain('phase ai enable --harness codex')
    expect(container.textContent).toContain("run /hooks and trust Phase's hooks")
    expect(tabNames('Where Codex runs')).toEqual(['Codex desktop', 'Codex CLI', 'Codex CLI remote'])
    await openTab('Codex CLI remote')
    expect(container.textContent).toContain('codex remote-control stop')
    expect(container.textContent).toContain('phase ai run -- codex remote-control --no-daemon')

    // Grok Build, which was Cursor, has no tab: Phase does not read its model traffic.
    expect(tabNames('AI tools')).toEqual(['Claude Code', 'Codex', 'OpenCode', 'VS Code Copilot'])
    expect(container.textContent).not.toContain('Cursor')
    expect(container.textContent).not.toContain('Grok')

    await openTab('OpenCode')
    expect(tabNames('Where OpenCode runs')).toEqual(['OpenCode CLI', 'OpenCode remote'])
    expect(container.textContent).toContain('phase ai run -- opencode')
    await openTab('OpenCode remote')
    expect(container.textContent).toContain('opencode pair --remote')

    await openTab('VS Code Copilot')
    expect(container.textContent).toContain('phase ai enable --harness copilot')
    expect(container.textContent).toContain('not the automatic proxy')
    expect(tabNames('Where VS Code Copilot runs')).toEqual(['VS Code'])
    expect(container.textContent).toContain("Phase does not read Copilot's model traffic")
  })

  test('a member who cannot see Agents gets the same CLI step', async () => {
    mockQueries([])

    await render(GUIDE_PERMISSIONS)
    // Signed in to the CLI is all this member's step asks, so it is done and starts closed.
    expect(container.textContent).not.toContain('phase ai enable')
    await act(async () => {
      Array.from(container.querySelectorAll('button'))
        .find((candidate) => candidate.textContent?.includes('Install and set up the CLI'))
        ?.click()
    })

    expect(skipFor(GetAgents)).toBe(true)
    expect(container.textContent).toContain('phase ai enable --harness claude-code')
  })

  test('the CLI step is done once the CLI is signed in and Phase AI has run', async () => {
    localStorage.setItem('hideGettingStartedGuide', 'true')
    mockQueries([agent()])
    await render(WITH_AGENTS)
    // Signed in, but no Agent has been seen: only the App is done.
    expect(hiddenGuideRow()?.textContent).toContain('1 of 4 steps done')

    await act(async () => root.unmount())
    root = createRoot(container)
    mockQueries([agent({ lastSeenAt: '2026-11-30T09:00:00Z' })])
    await render(WITH_AGENTS)
    expect(hiddenGuideRow()?.textContent).toContain('2 of 4 steps done')
  })

  test('Hide guide puts the guide away until Show guide, and this browser remembers it', async () => {
    mockQueries([])

    await render(GUIDE_PERMISSIONS)
    expect(hiddenGuideRow()).toBeNull()
    await act(async () => button('Hide guide')?.click())

    // Folded into one line: the CLI login and the App are done, members and syncing are not.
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

    expect(stepTitles()).toContain('Install and set up the CLI')
    expect(hiddenGuideRow()).toBeNull()
    expect(button('Hide guide')).toBeDefined()
    expect(localStorage.getItem('hideGettingStartedGuide')).toBeNull()
  })

  test('the hidden guide waits for its data before counting', async () => {
    localStorage.setItem('hideGettingStartedGuide', 'true')
    ;(useQuery as jest.Mock).mockReturnValue({ data: undefined, loading: true })

    await render(GUIDE_PERMISSIONS)

    expect(hiddenGuideRow()?.textContent).toContain('Getting started')
    expect(hiddenGuideRow()?.textContent).not.toContain('steps done')
  })

  test('a member who cannot follow the guide gets links to Apps, Members and Integrations', async () => {
    mockQueries([])

    // No IntegrationCredentials, so the guide is not shown.
    await render({ Apps: ['read'], Members: ['read'] })

    expect(stepTitles()).toEqual([])
    expect(hiddenGuideRow()).toBeNull()
    expect(linkTargets()).toEqual([
      '/acme/apps',
      '/acme/access/members',
      '/acme/integrations/syncs',
    ])
    expect(container.textContent).toContain('Go to Apps')
    expect(container.textContent).toContain('Go to Members')
    expect(container.textContent).toContain('Go to Integrations')
    expect(skipFor(GetDashboard)).toBe(true)
    expect(skipFor(GetAgents)).toBe(true)
  })

  test('each link shows only when the role can read that section', async () => {
    mockQueries([])

    await render({ Apps: ['read'] }, {})
    expect(linkTargets()).toEqual(['/acme/apps'])

    await render({ Members: ['read'], IntegrationCredentials: ['read'] }, {})
    expect(linkTargets()).toEqual(['/acme/access/members'])

    await render({}, { Integrations: ['read'] })
    expect(linkTargets()).toEqual(['/acme/integrations/syncs'])
  })

  test('a member who can read none of those sections sees nothing', async () => {
    mockQueries([])

    await render({ IntegrationCredentials: ['read'] }, {})

    expect(container.innerHTML).toBe('')
    expect(skipFor(GetDashboard)).toBe(true)
  })
})
