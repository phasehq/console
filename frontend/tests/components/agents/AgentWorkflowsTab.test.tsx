import React, { act, Suspense } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useMutation, useQuery } from '@apollo/client'
import AgentLayout from '@/app/[team]/agents/[agent]/layout'
import AgentOverviewPage from '@/app/[team]/agents/[agent]/page'
import AgentWorkflowsPage from '@/app/[team]/agents/[agent]/workflows/page'
import AgentLogsPage from '@/app/[team]/agents/[agent]/logs/page'
import AgentTokensPage from '@/app/[team]/agents/[agent]/tokens/page'
import AgentMembersPage from '@/app/[team]/agents/[agent]/members/page'
import AgentSettingsPage from '@/app/[team]/agents/[agent]/settings/page'
import { GetAgentDetail } from '@/graphql/queries/agents/getAgentDetail.gql'
import { GetAgentMemberships } from '@/graphql/queries/agents/getAgentMemberships.gql'

jest.mock('@/graphql/queries/agents/getAgentDetail.gql', () => ({
  GetAgentDetail: Symbol('GetAgentDetail'),
}))
jest.mock('@/graphql/queries/agents/getAgentAssets.gql', () => ({
  GetAgentAssets: Symbol('GetAgentAssets'),
}))
jest.mock('@/graphql/queries/agents/getAgentMemberships.gql', () => ({
  GetAgentMemberships: Symbol('GetAgentMemberships'),
}))
jest.mock('@/graphql/mutations/agents/manageAgents.gql', () => ({
  DeleteAgentWorkflowOp: Symbol('DeleteAgentWorkflowOp'),
  RevokeAgentTokenOp: Symbol('RevokeAgentTokenOp'),
  RevokeAgentWorkflowGrantOp: Symbol('RevokeAgentWorkflowGrantOp'),
  UpdateAgentOp: Symbol('UpdateAgentOp'),
}))
jest.mock('@/components/agents/HardenedRequestMarkdown', () => ({
  HardenedRequestMarkdown: ({ text }: { text: string }) => <div>{text}</div>,
}))
jest.mock('@apollo/client', () => ({
  ...jest.requireActual('@apollo/client'),
  useApolloClient: jest.fn(),
  useQuery: jest.fn(),
  useMutation: jest.fn(),
}))
const mockRouter = { push: jest.fn(), replace: jest.fn() }
let mockPathname = '/acme/agents/agent-1'
jest.mock('next/navigation', () => ({
  useRouter: () => mockRouter,
  usePathname: () => mockPathname,
}))
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: any) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))
jest.mock('@/components/agents/AgentEventLog', () => ({ AgentEventLog: () => null }))
jest.mock('@/components/agents/AgentMembers', () => ({
  AgentMembers: () => null,
  useAgentGlobalAccessMembers: () => ({ members: [], loading: false }),
}))
jest.mock('@/components/agents/AgentDialogs', () => ({
  AgentHarnessDialog: ({ children }: { children: (open: () => void) => React.ReactNode }) =>
    children(() => {}),
  AgentNameField: ({ agent }: { agent: { name: string } }) => <h2>{agent.name}</h2>,
  ConfirmAgentAction: ({
    actionLabel,
    triggerVariant,
    triggerProps,
  }: {
    actionLabel: string
    triggerVariant?: string
    triggerProps?: { icon?: { name: string } }
  }) => (
    <button type="button" data-variant={triggerVariant} data-icon={triggerProps?.icon?.name}>
      {actionLabel}
    </button>
  ),
  CreateWorkflowDialog: () => <button type="button">stub-create-workflow</button>,
  DeleteAgentDialog: () => <button type="button">stub-delete-agent</button>,
  EditWorkflowDialog: () => <button type="button">Edit</button>,
  GrantWorkflowDialog: () => <button type="button">Add Connection</button>,
  MintAgentTokenDialog: ({ workflows }: { workflows: Array<{ name: string }> }) => (
    <button type="button">stub-mint:{workflows.map(({ name }) => name).join(',')}</button>
  ),
}))
const rolePermissions = (permissions: Record<string, string[]>) =>
  JSON.stringify({
    permissions: { Agents: ['read', 'update'], AgentConnections: ['read'], ...permissions },
    app_permissions: {},
    agent_permissions: {
      AgentWorkflows: ['read', 'create', 'update', 'delete'],
      AgentTokens: ['create', 'read', 'delete'],
    },
    global_access: false,
  })
jest.mock('@/contexts/organisationContext', () => {
  const activeOrganisation = { id: 'org-1', memberId: 'member-1', role: { permissions: '' } }
  return {
    mockActiveOrganisation: activeOrganisation,
    organisationContext: jest
      .requireActual<typeof React>('react')
      .createContext({ activeOrganisation }),
  }
})
const setPermissions = (permissions: Record<string, string[]> = {}) => {
  jest.requireMock('@/contexts/organisationContext').mockActiveOrganisation.role.permissions =
    rolePermissions(permissions)
}
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true
// Headless UI checks for running animations, which jsdom does not implement.
Object.defineProperty(Element.prototype, 'getAnimations', {
  configurable: true,
  value: () => [],
})

const connection = (id: string, name: string, credential: string, provider: string) => ({
  id,
  name,
  serviceType: 'aws',
  state: 'active',
  hostRulesVersion: '1',
  authentication: {
    id: `${id}-credential`,
    name: credential,
    provider: { id: provider, name: provider },
  },
})

const staging = connection('staging', 'AWS staging', 'AWS staging keys', 'AWS')
const production = connection('production', 'AWS production', 'Deploy role', 'AWS Assume Role')

const workflow = (
  id: string,
  name: string,
  createdAt: string,
  grants: Array<ReturnType<typeof connection>>
) => ({
  id,
  name,
  createdAt,
  grants: grants.map((granted) => ({ id: `${id}-${granted.id}`, connection: granted })),
})

const pendingRequest = (
  id: string,
  workflowId: string,
  kind: string,
  connection: { id: string; name: string } | null,
  hoursLeft: number
) => ({
  id,
  kind,
  status: 'PENDING',
  serviceType: 'aws',
  credentialProvider: 'aws',
  credentialName: 'Billing exports',
  createdAt: '2026-09-07T00:00:00Z',
  expiresAt: new Date(Date.now() + hoursLeft * 3_600_000).toISOString(),
  agent: { id: 'agent-1' },
  workflow: { id: workflowId, name: workflowId },
  connection,
})

const mockDetail = (
  workflows: Array<ReturnType<typeof workflow>>,
  agentRequests: Array<ReturnType<typeof pendingRequest>> = [],
  tokens: Array<Record<string, unknown>> = [],
  status = 'ACTIVE'
) =>
  (useQuery as jest.Mock).mockImplementation((query, options) =>
    query === GetAgentMemberships
      ? { data: { agentMemberships: [] }, loading: false }
      : options?.variables?.agentId
        ? {
            data: {
              agents: [
                {
                  id: 'agent-1',
                  name: 'platform-ops',
                  harnessType: 'CLAUDE_CODE',
                  status,
                  lastSeenAt: null,
                  createdAt: '2026-09-01T00:00:00Z',
                  createdBy: { id: 'member-1', email: 'rohan@phase.dev', fullName: 'Rohan' },
                  memberships: [],
                  canManageMembers: true,
                  tokens,
                },
              ],
              agentWorkflows: workflows,
              agentRequests,
            },
            loading: false,
            error: undefined,
            refetch: jest.fn(),
          }
        : { data: { agentConnections: [staging, production], agentServiceTemplates: [] } }
  )

describe('Agent page', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    setPermissions()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    ;(useMutation as jest.Mock).mockReturnValue([jest.fn(), { loading: false }])
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  // Each tab is a page of its own under the Agent's layout, opened by its path.
  const PAGES: Record<string, () => React.ReactElement> = {
    '': () => <AgentOverviewPage />,
    workflows: () => <AgentWorkflowsPage />,
    logs: () => <AgentLogsPage />,
    tokens: () => <AgentTokensPage />,
    members: () => <AgentMembersPage />,
    settings: () => <AgentSettingsPage />,
  }
  const render = async (tab = '') => {
    mockPathname = tab ? `/acme/agents/agent-1/${tab}` : '/acme/agents/agent-1'
    await act(async () => {
      root.render(
        <Suspense fallback={<div>Loading</div>}>
          <AgentLayout params={Promise.resolve({ team: 'acme', agent: 'agent-1' })}>
            {PAGES[tab]()}
          </AgentLayout>
        </Suspense>
      )
      await new Promise((resolve) => setTimeout(resolve, 0))
    })
  }

  const section = (name: string) =>
    container.querySelector<HTMLElement>(`section[aria-label="${name} Workflow"]`)!
  const tab = (name: string) =>
    Array.from(container.querySelectorAll<HTMLElement>('[role="tab"]')).find((element) =>
      element.textContent?.startsWith(name)
    )!
  const button = (scope: Element, label: string) =>
    Array.from(scope.querySelectorAll('button')).find((element) => element.textContent === label)!
  const within = (scope: Element, selector: string) => Array.from(scope.querySelectorAll(selector))

  test('lists Workflows Default first, one line per granted Connection', async () => {
    setPermissions({ IntegrationCredentials: ['read'] })
    mockDetail([
      workflow('incident-response', 'Incident response', '2026-09-03T00:00:00Z', [
        production,
        staging,
      ]),
      workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging]),
      workflow('cost-reports', 'Cost reports', '2026-09-02T00:00:00Z', []),
    ])

    await render('workflows')

    const sections = Array.from(container.querySelectorAll('section[aria-label$=" Workflow"]'))
    expect(sections.map((element) => element.getAttribute('aria-label'))).toEqual([
      'Default Workflow',
      'Cost reports Workflow',
      'Incident response Workflow',
    ])
    // The token dialog offers the same order, so it opens on Default.
    expect(container.textContent).toContain('stub-mint:Default,Cost reports,Incident response')

    const defaultRows = section('Default').querySelectorAll('li')
    expect(defaultRows).toHaveLength(1)
    expect(defaultRows[0].textContent).toBe('AWS stagingAWS staging keys · AWSActiveExpiryRevoke')
    expect(section('Default').textContent).toContain('default-')
    expect(section('Incident response').querySelectorAll('li')).toHaveLength(2)

    // A Workflow without grants offers the setup prompt inline.
    expect(section('Cost reports').textContent).toContain('No Connections granted')
    expect(section('Cost reports').textContent).toContain('Copy setup prompt')
  })

  test('an app grant names the app and environments, when it ends and until when it may write', async () => {
    const writeUntil = new Date(Date.now() + 2 * 3_600_000).toISOString()
    const appWorkflow = {
      ...workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', []),
      grants: [
        {
          id: 'grant-app',
          expiresAt: new Date(Date.now() + 26 * 3_600_000).toISOString(),
          temporaryAllows: ['create', 'update', 'delete'].map((name) => ({
            id: `allow-${name}`,
            class: name,
            expiresAt: writeUntil,
          })),
          app: { id: 'app-1', name: 'orders' },
          environments: [
            { id: 'env-dev', name: 'Development' },
            { id: 'env-stg', name: 'Staging' },
          ],
          connection: {
            id: 'app-connection',
            name: 'orders secrets',
            serviceType: 'phase_app',
            state: 'active',
            hostRulesVersion: '1',
            authentication: null,
          },
        },
      ],
    }
    mockDetail([appWorkflow as any])
    await render('workflows')

    const row = section('Default').querySelector('li')!
    expect(row.textContent).toContain('orders secrets')
    expect(row.textContent).toContain('orders · Development, Staging')
    expect(row.textContent).not.toContain('Credentials needed')
    expect(row.textContent).toMatch(/Write access until /)
    expect(row.textContent).toContain('Ends in 1 day')
    expect(button(row, 'Revoke')).toBeDefined()
  })

  test('an app grant withholds the names the viewer cannot access, and counts them', async () => {
    const grant = (id: string, extra: Record<string, unknown>) => ({
      id,
      expiresAt: null,
      temporaryAllows: [],
      connection: {
        id: `connection-${id}`,
        name: `secrets ${id}`,
        serviceType: 'phase_app',
        state: 'active',
        hostRulesVersion: '1',
        authentication: null,
      },
      ...extra,
    })
    mockDetail([
      {
        ...workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', []),
        grants: [
          grant('none', {
            app: null,
            appRestricted: true,
            environments: [],
            hiddenEnvironmentCount: 2,
          }),
          grant('some', {
            app: { id: 'app-1', name: 'orders' },
            appRestricted: false,
            environments: [{ id: 'env-dev', name: 'Development' }],
            hiddenEnvironmentCount: 1,
          }),
        ],
      } as any,
    ])
    await render('workflows')

    const [none, some] = Array.from(section('Default').querySelectorAll('li'))
    expect(none.textContent).toContain("An app you can't access")
    expect(none.textContent).not.toContain('App deleted')
    expect(none.querySelector('[data-withheld]')).not.toBeNull()
    expect(some.textContent).toContain("orders · Development+1 more you can't access")
  })

  test('offers Expiry only on a grant the member could have given', async () => {
    const row = (id: string, serviceType: string, extra: Record<string, unknown> = {}) => ({
      id,
      expiresAt: null,
      temporaryAllows: [],
      connection: {
        id: `connection-${id}`,
        name: id,
        serviceType,
        state: 'active',
        hostRulesVersion: '1',
        authentication: null,
      },
      ...extra,
    })
    const app = { id: 'app-1', name: 'orders' }
    const environments = [{ id: 'env-dev', name: 'Development' }]
    const grants = [
      row('packaged', 'aws'),
      row('custom', 'http'),
      row('app', 'phase_app', { app, environments, hiddenEnvironmentCount: 0 }),
      row('app-partly-hidden', 'phase_app', { app, environments, hiddenEnvironmentCount: 1 }),
      row('app-withheld', 'phase_app', { app: null, appRestricted: true, environments: [] }),
      {
        ...row('paused', 'http'),
        connection: { ...row('paused', 'http').connection, state: 'pending' },
      },
    ]
    const offered = async () => {
      mockDetail([
        { ...workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', []), grants } as any,
      ])
      await render('workflows')
      return Object.fromEntries(
        Array.from(section('Default').querySelectorAll('li')).map((item, index) => [
          grants[index].id,
          within(item, 'button').map((element) => element.textContent),
        ])
      )
    }

    // Without reading integration credentials, a packaged service's grant is not theirs to give.
    const without = await offered()
    expect(without.packaged).toEqual(['Revoke'])
    expect(without.custom).toEqual(['Expiry', 'Revoke'])
    expect(without.app).toEqual(['Expiry', 'Revoke'])
    // Nor is an app's, without access to the app and every environment it covers.
    expect(without['app-partly-hidden']).toEqual(['Revoke'])
    expect(without['app-withheld']).toEqual(['Revoke'])
    // A Connection that is not active cannot be granted, so its grant cannot be changed.
    expect(without.paused).toEqual(['Revoke'])

    setPermissions({ IntegrationCredentials: ['read'] })
    expect((await offered()).packaged).toEqual(['Expiry', 'Revoke'])
  })

  test('offers the setup prompt in every Workflow that has no Connection', async () => {
    mockDetail([
      workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', []),
      workflow('releases', 'Releases', '2026-09-02T00:00:00Z', []),
    ])

    await render('workflows')

    expect(container.textContent?.match(/Copy setup prompt/g)).toHaveLength(2)
    // The prompts to try live on the Overview tab.
    expect(container.textContent).not.toContain('Try this in your Agent')
  })

  test('lists each pending request in its Workflow, above the grants', async () => {
    setPermissions({ AgentRequests: ['read'] })
    mockDetail(
      [
        workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging]),
        workflow('cost-reports', 'Cost reports', '2026-09-02T00:00:00Z', []),
      ],
      [
        pendingRequest('setup-1', 'cost-reports', 'CONNECTION_SETUP', null, 72),
        pendingRequest('update-1', 'default-workflow', 'CREDENTIAL_UPDATE', staging, 5),
      ]
    )

    await render('workflows')

    const detailQuery = (useQuery as jest.Mock).mock.calls.find(
      ([, options]) => options?.variables?.agentId
    )!
    expect(detailQuery[1].variables).toMatchObject({ includeRequests: true })

    const defaultRows = section('Default').querySelectorAll('li')
    expect(defaultRows).toHaveLength(2)
    expect(defaultRows[0].textContent).toContain('AWS staging')
    expect(defaultRows[0].textContent).toContain('Credential update · Expires in 5 hours')
    expect(defaultRows[0].textContent).toContain('Pending')
    expect(defaultRows[0].querySelector('a')!.getAttribute('href')).toBe(
      '/acme/requests?request=update-1'
    )
    // Review is the amber link used in every request list, always visible.
    expect(defaultRows[0].querySelector('a button')!.className).toContain('text-amber-700')
    expect(defaultRows[0].innerHTML).not.toContain('opacity-0')
    expect(defaultRows[1].textContent).toContain('Revoke')

    // A Workflow waiting on its first Connection shows the request, not the empty note.
    const costRows = section('Cost reports').querySelectorAll('li')
    expect(costRows).toHaveLength(1)
    expect(costRows[0].textContent).toContain('Connection setup · Expires in 3 days')
    expect(section('Cost reports').textContent).not.toContain('No Connections granted')

    expect(tab('Workflows').textContent).toBe('Workflows 22 pending')
  })

  test('shows requests to members who cannot see Connection details', async () => {
    setPermissions({ AgentRequests: ['read'], AgentConnections: [] })
    mockDetail(
      [workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])],
      [pendingRequest('update-1', 'default-workflow', 'CREDENTIAL_UPDATE', staging, 30)]
    )

    await render('workflows')

    const rows = section('Default').querySelectorAll('li')
    expect(rows).toHaveLength(1)
    expect(rows[0].textContent).toContain('Credential update')
    expect(section('Default').textContent).toContain(
      'Connection metadata is restricted for your role.'
    )
    expect(section('Default').textContent).not.toContain('Revoke')
  })

  test('skips requests for members who cannot read them', async () => {
    mockDetail([workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])])

    await render()

    const detailQuery = (useQuery as jest.Mock).mock.calls.find(
      ([, options]) => options?.variables?.agentId
    )!
    expect(detailQuery[1].variables).toMatchObject({ includeRequests: false })
    expect(tab('Workflows').textContent).toBe('Workflows 1')
  })

  test('offers Generate token once, beside the tabs, on every tab', async () => {
    mockDetail(
      [workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])],
      [],
      [
        {
          id: 'token-1',
          name: 'ops-runner',
          createdAt: '2026-09-02T00:00:00Z',
          expiresAt: null,
          lastUsedAt: null,
          workflow: { id: 'default-workflow', name: 'Default' },
        },
      ]
    )

    for (const tab of [undefined, 'tokens']) {
      await render(tab)
      expect(container.textContent?.match(/stub-mint/g)).toHaveLength(1)
    }
    // On phones the tabs take the full row and Generate token wraps under them, on the right.
    const tabs = container.querySelector('[role="tablist"]')!.parentElement!
    expect(tabs.className).toContain('basis-full')
    expect(tabs.parentElement!.className).toContain('flex-wrap')
    const mint = Array.from(tabs.parentElement!.children).find((child) =>
      child.textContent?.includes('stub-mint')
    )!
    expect(mint.className).toContain('ml-auto')
    expect(mint.className).toContain('sm:border-b')
    expect(container.textContent).toContain('Each token logs the Phase CLI into one Workflow.')
  })

  test('token rows show a red Revoke on hover, as other token lists do', async () => {
    mockDetail(
      [workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])],
      [],
      [
        {
          id: 'token-1',
          name: 'ops-runner',
          createdAt: '2026-09-02T00:00:00Z',
          expiresAt: null,
          lastUsedAt: null,
          workflow: { id: 'default-workflow', name: 'Default' },
        },
      ]
    )

    await render('tokens')

    const row = Array.from(container.querySelectorAll('tbody tr')).find((element) =>
      element.textContent?.includes('ops-runner')
    )!
    const revoke = Array.from(row.querySelectorAll('button')).find(
      (button) => button.textContent === 'Revoke'
    )!
    expect(revoke.dataset.variant).toBe('danger')
    // Revoke takes the X; only Delete takes the trash can.
    expect(revoke.dataset.icon).toBe('FaTimes')
    expect(row.classList).toContain('group')
    // Hidden until hover only where the pointer can hover; touch screens always show it.
    expect(revoke.parentElement!.className).toContain('[@media(hover:hover)]:opacity-0')
    expect(revoke.parentElement!.classList).not.toContain('opacity-0')
    expect(revoke.parentElement!.className).toContain('group-hover:opacity-100')
  })

  test('links each tab to a page of its own, and opens the one the path names', async () => {
    mockDetail([workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])])

    await render('members')

    expect(
      within(container, '[role="tab"]').map((element) => element.getAttribute('href'))
    ).toEqual([
      '/acme/agents/agent-1',
      '/acme/agents/agent-1/workflows',
      '/acme/agents/agent-1/logs',
      '/acme/agents/agent-1/tokens',
      '/acme/agents/agent-1/members',
      '/acme/agents/agent-1/settings',
    ])
    expect(tab('Members').getAttribute('aria-selected')).toBe('true')
    expect(tab('Overview').getAttribute('aria-selected')).toBe('false')
    const detail = (useQuery as jest.Mock).mock.calls.find(([query]) => query === GetAgentDetail)!
    expect(Object.keys(detail[1].variables).sort()).toEqual([
      'agentId',
      'includeRequests',
      'organisationId',
    ])

    // The Overview is the Agent's own address.
    await render()
    expect(tab('Overview').getAttribute('aria-selected')).toBe('true')
  })

  test('Workflow cards show their buttons on hover, with a red Delete and Revoke', async () => {
    mockDetail([
      workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging]),
      workflow('releases', 'Releases', '2026-09-02T00:00:00Z', [production]),
    ])

    await render('workflows')

    const card = section('Releases')
    expect(card.classList).toContain('group/workflow')
    const remove = button(card, 'Delete')
    expect(remove.dataset.variant).toBe('danger')
    expect(remove.dataset.icon).toBe('FaTrashAlt')
    expect(remove.parentElement!.className).toContain('group-hover/workflow:opacity-100')
    expect(button(card, 'Add Connection').parentElement).toBe(remove.parentElement)
    // In the card's header, beside the name, above the grants.
    const header = remove.parentElement!.parentElement!
    expect(header.parentElement).toBe(card)
    expect(header.querySelector('h3')!.textContent).toBe('Releases')

    const grant = card.querySelector('li')!
    const revoke = button(grant, 'Revoke')
    expect(revoke.dataset.variant).toBe('danger')
    expect(revoke.dataset.icon).toBe('FaTimes')
    expect(grant.classList).toContain('group/grant')
    expect(revoke.parentElement!.className).toContain('group-hover/grant:opacity-100')
    // Header and grant rows share the card's padding, so Delete and Revoke line up.
    expect(card.querySelector('ul')!.parentElement).toBe(card)
    expect(header.className).toContain('px-4')
    expect(grant.className).toContain('px-4')
  })

  test("keeps the settings in a Settings tab laid out like an App's", async () => {
    setPermissions({ Agents: ['read', 'update', 'delete'] })
    mockDetail([workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])])

    await render('settings')

    expect(tab('Settings').getAttribute('aria-selected')).toBe('true')
    expect(
      within(container, 'section[aria-label]').map((element) => element.getAttribute('aria-label'))
    ).toEqual(['Agent', 'Leak protection', 'Encryption', 'Danger Zone'])
    const agentSection = container.querySelector<HTMLElement>('section[aria-label="Agent"]')!
    expect(agentSection.textContent).toContain('by Rohan')
    expect(agentSection.textContent).toContain('Never seen')
    expect(agentSection.textContent).toContain('agent-1')
    expect(button(agentSection, 'Change').getAttribute('aria-label')).toBe('Change harness')
    expect(container.querySelector('section[aria-label="Encryption"]')!.textContent).toContain(
      'Server-side KMS'
    )

    // Both actions sit in the Danger Zone. Disabling is reversible and for emergencies: a plain
    // row that says when to use it and what it does, and only its button is amber.
    const danger = container.querySelector<HTMLElement>('section[aria-label="Danger Zone"]')!
    const disable = button(danger, 'Disable')
    const disableRow = disable.closest<HTMLElement>('.rounded-lg')!
    expect(disableRow.textContent).toContain('Disable Agent')
    expect(disableRow.textContent).toContain('For emergencies')
    expect(disableRow.textContent).toContain('Its tokens are refused straight away')
    expect(disableRow.textContent).toContain('within 15 seconds')
    expect(disableRow.textContent).not.toContain('Nothing is deleted')
    expect(disable.className).toContain('bg-amber-700')
    expect(disableRow.className.split(' ')).toEqual(
      expect.arrayContaining(['rounded-lg', 'p-3', 'ring-1', 'ring-inset', 'ring-neutral-500/20'])
    )
    expect(disableRow.className).not.toMatch(/amber|red|bg-/)
    // The button never shares a squeezed row with the text.
    expect(disable.parentElement!.className).toContain('shrink-0')

    // Only deleting is irreversible, so only its row is red.
    expect(container.textContent?.match(/stub-delete-agent/g)).toHaveLength(1)
    const deleteRow = button(danger, 'stub-delete-agent').closest<HTMLElement>('.rounded-lg')!
    expect(deleteRow).not.toBe(disableRow)
    expect(deleteRow.className.split(' ')).toEqual(
      expect.arrayContaining([
        'rounded-lg',
        'bg-red-400/10',
        'p-3',
        'ring-1',
        'ring-inset',
        'ring-red-500/40',
      ])
    )
  })

  test('offers Enable for a disabled Agent in the same plain row of the Danger Zone', async () => {
    setPermissions({ Agents: ['read', 'update', 'delete'] })
    mockDetail(
      [workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])],
      [],
      [],
      'DISABLED'
    )

    await render('settings')

    const danger = container.querySelector<HTMLElement>('section[aria-label="Danger Zone"]')!
    const enable = button(danger, 'Enable')
    const enableRow = enable.closest<HTMLElement>('.rounded-lg')!
    expect(enableRow.textContent).toContain('Enable Agent')
    expect(enableRow.textContent).toContain('Its tokens and Workflows work again')
    expect(enable.className).not.toContain('amber')
    expect(enableRow.className.split(' ')).toEqual(
      expect.arrayContaining(['rounded-lg', 'p-3', 'ring-1', 'ring-inset', 'ring-neutral-500/20'])
    )
    expect(enableRow.className).not.toMatch(/amber|bg-/)
  })

  test('shows read-only settings, with no Danger Zone, to members who cannot change the Agent', async () => {
    setPermissions({ Agents: ['read'] })
    mockDetail([workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])])

    await render('settings')

    expect(
      within(container, 'section[aria-label]').map((element) => element.getAttribute('aria-label'))
    ).toEqual(['Agent', 'Leak protection', 'Encryption'])
    expect(button(container, 'Change')).toBeUndefined()
  })

  test('opens on the Overview, which carries neither settings nor the danger zone', async () => {
    setPermissions({ Agents: ['read', 'update', 'delete'] })
    mockDetail(
      [workflow('default-workflow', 'Default', '2026-09-01T00:00:00Z', [staging])],
      [],
      [
        {
          id: 'token-1',
          name: 'ops-runner',
          createdAt: '2026-09-02T00:00:00Z',
          expiresAt: null,
          lastUsedAt: null,
          workflow: { id: 'default-workflow', name: 'Default' },
        },
      ]
    )

    await render()

    expect(tab('Overview').getAttribute('aria-selected')).toBe('true')
    // The log shows its own live state, so its tab has no count.
    expect(tab('Logs').textContent).toBe('Logs')
    expect(tab('Settings').textContent).toBe('Settings')
    expect(container.querySelector('section[aria-label="Tokens"]')!.textContent).toContain(
      'ops-runner'
    )
    expect(container.querySelector('section[aria-label="Danger Zone"]')).toBeNull()
    // The header is the Agent's identity; the rest of its metadata is in Settings.
    expect(container.textContent).not.toContain('Server-side KMS')
    expect(container.textContent).not.toContain('by Rohan')
    expect(container.textContent).not.toContain('Never seen')
    expect(container.textContent).toContain('platform-ops')
    expect(container.querySelector('input[aria-label="Agent name"]')).toBeNull()

    // View all opens the matching tab's page.
    await act(async () => button(container, 'View all').click())
    expect(mockRouter.push).toHaveBeenCalledWith('/acme/agents/agent-1/workflows')
    await render('workflows')
    expect(tab('Workflows').getAttribute('aria-selected')).toBe('true')
    expect(section('Default')).not.toBeNull()

    await render('tokens')
    expect(tab('Tokens').getAttribute('aria-selected')).toBe('true')
    expect(container.querySelector('section[aria-label="Danger Zone"]')).toBeNull()
  })
})
