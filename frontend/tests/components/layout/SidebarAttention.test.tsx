import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useQuery } from '@apollo/client'
import { usePathname } from 'next/navigation'
import Sidebar from '@/components/layout/Sidebar'
import { SidebarContext } from '@/contexts/sidebarContext'
import {
  useCanReadAgentRequests,
  usePendingAgentRequestCount,
  usePendingAgentRequests,
  type PendingAgentRequest,
} from '@/utils/agents/pendingRequests'

jest.mock('@/utils/agents/pendingRequests', () => ({
  useCanReadAgentRequests: jest.fn(),
  usePendingAgentRequestCount: jest.fn(),
  usePendingAgentRequests: jest.fn(),
}))
jest.mock('next/navigation', () => ({ usePathname: jest.fn() }))
jest.mock('@apollo/client', () => ({ useQuery: jest.fn() }))
jest.mock('@/graphql/queries/getApps.gql', () => ({ GetApps: 'GetApps' }))
jest.mock('@/graphql/queries/agents/getAgents.gql', () => ({ GetAgents: 'GetAgents' }))
jest.mock('@/graphql/queries/billing/getOrganisationBillingIssue.gql', () => ({
  GetOrganisationBillingIssue: 'GetOrganisationBillingIssue',
}))
jest.mock('@/utils/app', () => ({ sortApps: (apps: unknown[]) => apps }))
jest.mock('@/apollo/client', () => ({ handleSignout: jest.fn() }))
jest.mock('@/contexts/userContext', () => ({ useSession: () => ({ data: null }) }))
jest.mock('@/components/common/StatusIndicator', () => ({
  STATUS_PAGE_BASE_URL: '',
  statusColor: () => '',
  useSystemStatus: () => ({ status: null, isLoading: false }),
}))
jest.mock('@/components/common/CommandPalette', () => ({
  openCommandPalette: jest.fn(),
  useModifierKey: () => 'Ctrl',
}))
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: any) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))
jest.mock('@/contexts/organisationContext', () => {
  const activeOrganisation: {
    id: string
    name: string
    plan: string
    role: Record<string, string>
  } = { id: 'org-1', name: 'acme', plan: 'FR', role: { name: 'Owner' } }
  return {
    mockActiveOrganisation: activeOrganisation,
    organisationContext: jest
      .requireActual<typeof React>('react')
      .createContext({ activeOrganisation, organisations: [activeOrganisation] }),
  }
})
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('Sidebar attention', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    // Wide enough that the sidebar does not collapse itself.
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    ;(usePathname as jest.Mock).mockReturnValue('/acme/apps')
    ;(useQuery as jest.Mock).mockImplementation(() => ({ data: undefined }))
    delete jest.requireMock('@/contexts/organisationContext').mockActiveOrganisation.role
      .permissions
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  const render = async (
    pending: number,
    sidebarState: 'expanded' | 'collapsed',
    canRead = true,
    requests: PendingAgentRequest[] = []
  ) => {
    ;(useCanReadAgentRequests as jest.Mock).mockReturnValue(canRead)
    ;(usePendingAgentRequestCount as jest.Mock).mockReturnValue(canRead ? pending : 0)
    ;(usePendingAgentRequests as jest.Mock).mockReturnValue(canRead ? requests : [])
    await act(async () =>
      root.render(
        <SidebarContext.Provider value={{ sidebarState, setUserPreference: jest.fn() }}>
          <Sidebar />
        </SidebarContext.Provider>
      )
    )
  }

  const linksTo = (href: string) =>
    Array.from(container.querySelectorAll<HTMLAnchorElement>(`a[href="${href}"]`))
  const agentsLinks = () => linksTo('/acme/agents')
  const requestsLinks = () => linksTo('/acme/requests')
  // The desktop nav's links under a path, in order.
  const desktopLinksUnder = (prefix: string) =>
    Array.from(container.querySelectorAll('nav')[0].querySelectorAll<HTMLAnchorElement>('a'))
      .filter((link) => link.getAttribute('href')!.startsWith(prefix))
      .map((link) => ({
        name: link.textContent,
        href: link.getAttribute('href'),
        title: link.title,
      }))

  const agent = (id: string, lastSeenAt: string | null, createdAt: string) => ({
    id,
    name: id,
    lastSeenAt,
    createdAt,
  })
  const serveAgents = (agents: ReturnType<typeof agent>[]) =>
    (useQuery as jest.Mock).mockImplementation((query: string, options?: { skip?: boolean }) =>
      query === 'GetAgents' && !options?.skip ? { data: { agents } } : { data: undefined }
    )
  const letReadAgents = () => {
    jest.requireMock('@/contexts/organisationContext').mockActiveOrganisation.role.permissions =
      JSON.stringify({
        permissions: { Agents: ['read'] },
        app_permissions: {},
        global_access: false,
      })
  }
  const request = (id: string, title: string, agentName = 'release-bot'): PendingAgentRequest => ({
    id,
    title,
    kind: 'CONNECTION_SETUP',
    agentName,
  })

  test('lists the most recently active Agents under AI Agents, then a link to the rest', async () => {
    letReadAgents()
    serveAgents([
      agent('never-seen', null, '2026-11-20T00:00:00Z'),
      agent('seen-oldest', '2026-11-01T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('seen-newest', '2026-11-29T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('seen-middle', '2026-11-15T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('never-seen-older', null, '2026-11-10T00:00:00Z'),
      agent('seen-second', '2026-11-28T00:00:00Z', '2026-10-01T00:00:00Z'),
    ])
    await render(0, 'expanded')

    expect(desktopLinksUnder('/acme/agents/').map(({ name, href }) => [name, href])).toEqual([
      ['seen-newest', '/acme/agents/seen-newest'],
      ['seen-second', '/acme/agents/seen-second'],
      ['seen-middle', '/acme/agents/seen-middle'],
      ['seen-oldest', '/acme/agents/seen-oldest'],
      // Never seen: newest first.
      ['never-seen', '/acme/agents/never-seen'],
      ['All agents (6)', '/acme/agents/all'],
    ])
  })

  test('keeps the open Agent listed when it is not one of the most recent', async () => {
    letReadAgents()
    serveAgents([
      agent('a1', '2026-11-29T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('a2', '2026-11-28T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('a3', '2026-11-27T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('a4', '2026-11-26T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('a5', '2026-11-25T00:00:00Z', '2026-10-01T00:00:00Z'),
      agent('opened', null, '2026-01-01T00:00:00Z'),
    ])
    ;(usePathname as jest.Mock).mockReturnValue('/acme/agents/opened')
    await render(0, 'expanded')

    const links = desktopLinksUnder('/acme/agents/')
    expect(links.map(({ name }) => name)).toEqual(['a1', 'a2', 'a3', 'a4', 'a5', 'opened'])
    expect(
      container.querySelector('a[href="/acme/agents/opened"]')!.getAttribute('aria-current')
    ).toBe('page')
  })

  test('does not ask for Agents a member cannot read', async () => {
    serveAgents([agent('hidden', '2026-11-29T00:00:00Z', '2026-10-01T00:00:00Z')])
    await render(0, 'expanded')

    expect(desktopLinksUnder('/acme/agents/')).toEqual([])
    const agentsCall = (useQuery as jest.Mock).mock.calls.find(([query]) => query === 'GetAgents')
    expect(agentsCall[1].skip).toBe(true)
  })

  test('lists the newest pending requests under Change Requests, each opening the request', async () => {
    await render(7, 'expanded', true, [
      request('r-1', 'Read access to lab-app Development'),
      request('r-2', '', 'deploy-bot'),
    ])

    expect(desktopLinksUnder('/acme/requests?')).toEqual([
      {
        name: 'Read access to lab-app Development',
        href: '/acme/requests?request=r-1',
        title: 'release-bot: Read access to lab-app Development',
      },
      // A request with no title is named by its kind.
      {
        name: 'Connection setup',
        href: '/acme/requests?request=r-2',
        title: 'deploy-bot: Connection setup',
      },
    ])
    const all = desktopLinksUnder('/acme/requests').filter(({ href }) => href === '/acme/requests')
    expect(all.map(({ name }) => name)).toEqual(['Change Requests7', 'All pending (7)'])
  })

  test('adds no request links when every pending request is listed', async () => {
    await render(1, 'expanded', true, [request('r-1', 'Rotate the Stripe key')])

    const links = desktopLinksUnder('/acme/requests')
    expect(links.map(({ name }) => name)).toEqual(['Change Requests1', 'Rotate the Stripe key'])
  })

  test('counts pending requests on the Change Requests item and names them', async () => {
    await render(2, 'expanded')

    const [desktop, mobile] = requestsLinks()
    expect(desktop.getAttribute('aria-label')).toBe('Change Requests, 2 pending change requests')
    expect(desktop.textContent).toBe('Change Requests2')
    // The mobile tab bar has no room for a count, so it shows a dot.
    expect(mobile.getAttribute('aria-label')).toBe('Change Requests, 2 pending change requests')
    expect(mobile.querySelector('.bg-amber-500')).not.toBeNull()
  })

  test('shows the count once, on Change Requests and not on the AI Agents item', async () => {
    await render(2, 'expanded')

    const [desktop, mobile] = agentsLinks()
    expect(desktop.getAttribute('aria-label')).toBe('AI Agents (Beta)')
    expect(desktop.textContent).toBe('AI AgentsBeta')
    expect(desktop.querySelector('.bg-amber-500')).toBeNull()
    expect(mobile.querySelector('.bg-amber-500')).toBeNull()
    expect(container.querySelectorAll('nav')[0].querySelectorAll('.bg-amber-500')).toHaveLength(1)
  })

  test('sits right after AI Agents and carries no stage badge', async () => {
    await render(0, 'expanded')

    const desktop = Array.from(container.querySelectorAll('nav')[0].querySelectorAll('a')).map(
      (link) => link.getAttribute('href')
    )
    expect(desktop.indexOf('/acme/requests')).toBe(desktop.indexOf('/acme/agents') + 1)
    const [link] = requestsLinks()
    expect(link.textContent).toBe('Change Requests')
    expect(link.getAttribute('aria-label')).toBeNull()
  })

  test('shows a dot on the icon when the sidebar is collapsed', async () => {
    await render(1, 'collapsed')

    const [desktop] = requestsLinks()
    expect(desktop.getAttribute('aria-label')).toBe('Change Requests, 1 pending change request')
    expect(desktop.querySelector('.text-base .bg-amber-500')).not.toBeNull()
  })

  test('adds nothing without pending requests', async () => {
    await render(0, 'expanded')

    const [desktop, mobile] = requestsLinks()
    expect(desktop.getAttribute('aria-label')).toBeNull()
    expect(desktop.textContent).toBe('Change Requests')
    expect(container.querySelector('.bg-amber-500')).toBeNull()
    expect(mobile.getAttribute('aria-label')).toBe('Change Requests')
  })

  test('hides Requests from members who cannot read change requests', async () => {
    await render(3, 'expanded', false)

    expect(requestsLinks()).toHaveLength(0)
    expect(container.querySelector('.bg-amber-500')).toBeNull()
    // The mobile tab bar still lists the other sections.
    const tabBar = container.querySelectorAll('nav')[1]
    expect(tabBar.querySelector('a[href="/acme/integrations"]')).not.toBeNull()
  })
})
