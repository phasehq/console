import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useQuery } from '@apollo/client'
import { AgentOverview } from '@/components/agents/AgentOverview'
import type { MeshRequestChip } from '@/components/agents/AgentMeshUtils'
import {
  PHASE_APP_PROMPT,
  PHASE_CANARY,
  PHASE_CANARY_PROMPT,
  THIRD_PARTY_PROMPT,
} from '@/utils/agents/tryPrompts'

jest.mock('@/graphql/queries/agents/getAgentMemberships.gql', () => ({
  GetAgentMemberships: Symbol('GetAgentMemberships'),
}))
jest.mock('@apollo/client', () => ({
  ...jest.requireActual('@apollo/client'),
  useQuery: jest.fn(),
}))
jest.mock('@/components/common/CopyButton', () => ({
  __esModule: true,
  default: ({ value }: { value: string }) => <button type="button">stub-copy:{value}</button>,
}))
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: any) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

// Relative times read the real clock, so request dates are relative to it.
const NOW = Date.now()
const HOUR = 3_600_000

const request = (id: string, workflowId: string, kind = 'SETUP'): MeshRequestChip => ({
  id,
  kind,
  workflowId,
  connectionId: null,
  workflowName: workflowId,
  targetLabel: `${id} target`,
  createdAt: new Date(NOW - HOUR).toISOString(),
  expiresAt: new Date(NOW + 50 * HOUR).toISOString(),
})

const workflow = (id: string, grants = 1) => ({ id, name: id, grants: Array(grants).fill({}) })

const token = (id: string, createdAt: string, lastUsedAt: string | null = null) => ({
  id,
  name: id,
  createdAt,
  lastUsedAt,
  workflow: { name: 'Default' },
})

const membership = (id: string, fullName: string, workflows: number) => ({
  id,
  member: { id: `member-${id}`, fullName, email: `${id}@example.com` },
  workflows: Array.from({ length: workflows }, (_, index) => ({ id: `workflow-${index}` })),
})

describe('AgentOverview', () => {
  let container: HTMLDivElement
  let root: Root
  const onOpenTab = jest.fn()

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    ;(useQuery as jest.Mock).mockReturnValue({
      data: {
        agentMemberships: [membership('ada', 'Ada Developer', 2), membership('lin', 'Lin', 1)],
      },
    })
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  const render = async (props: Partial<React.ComponentProps<typeof AgentOverview>> = {}) => {
    await act(async () => {
      root.render(
        <AgentOverview
          organisationId="org-1"
          agentId="agent-1"
          team="acme"
          workflows={[workflow('Default'), workflow('Deploys', 2)]}
          tokens={[
            token('older', '2026-09-01T00:00:00Z', '2026-09-09T00:00:00Z'),
            token('newer', '2026-09-05T00:00:00Z'),
          ]}
          pendingRequests={[]}
          canReadTokens
          canReadMembers
          now={NOW}
          onOpenTab={onOpenTab}
          {...props}
        />
      )
    })
  }

  const card = (title: string) =>
    container.querySelector<HTMLElement>(`section[aria-label="${title}"]`)!
  const rows = (scope: Element) =>
    Array.from(scope.querySelectorAll('li')).map((row) => row.textContent)

  test('summarises Workflows, tokens and members, newest token first', async () => {
    await render({ pendingRequests: [request('setup-1', 'Deploys')] })

    expect(card('Workflows').querySelector('h3')!.textContent).toBe('Workflows2')
    expect(rows(card('Workflows'))).toEqual(['Default1 grant', 'Deploys2 grants · 1 pending'])
    expect(rows(card('Tokens'))).toEqual([
      'newerDefaultNever used',
      expect.stringMatching(/^olderDefaultUsed /),
    ])
    expect(rows(card('Members'))).toEqual(['ADAda Developer2 Workflows', 'LLin1 Workflow'])
  })

  test('counts and lists owners and admins in Members, as the Members tab does', async () => {
    await render({
      globalAccessMembers: [
        { id: 'owner-1', fullName: 'Nimish', email: 'owner@example.com', role: { name: 'Owner' } },
      ],
    })

    expect(card('Members').querySelector('h3')!.textContent).toBe('Members3')
    expect(rows(card('Members'))).toEqual([
      'NNimishOwnerAll Workflows',
      'ADAda Developer2 Workflows',
      'LLin1 Workflow',
    ])
  })

  test('counts an owner alone as one member, not as none', async () => {
    ;(useQuery as jest.Mock).mockReturnValue({ data: { agentMemberships: [] } })
    await render({
      globalAccessMembers: [{ id: 'owner-1', fullName: 'Nimish', role: { name: 'Owner' } }],
    })

    expect(card('Members').querySelector('h3')!.textContent).toBe('Members1')
    expect(card('Members').textContent).not.toContain('No members assigned')
  })

  test('puts View all at the bottom of each card, opening its tab', async () => {
    await render()

    for (const [title, tab] of [
      ['Workflows', 'Workflows'],
      ['Tokens', 'Tokens'],
      ['Members', 'Members'],
    ]) {
      const viewAll = card(title).querySelector<HTMLButtonElement>(
        `button[aria-label="View all ${title}"]`
      )!
      expect(viewAll.textContent).toBe('View all')
      expect(card(title).lastElementChild!.contains(viewAll)).toBe(true)
      await act(async () => viewAll.click())
      expect(onOpenTab).toHaveBeenLastCalledWith(tab)
    }
  })

  test('lists five items per card, then counts the rest', async () => {
    await render({
      workflows: Array.from({ length: 7 }, (_, index) => workflow(`Workflow ${index}`)),
    })

    expect(card('Workflows').querySelectorAll('li')).toHaveLength(5)
    expect(card('Workflows').textContent).toContain('and 2 more')
  })

  test('caps pending requests at three rows, one line each', async () => {
    await render({
      pendingRequests: [
        request('update-1', 'Deploys', 'CREDENTIAL_UPDATE'),
        request('setup-1', 'Default'),
        request('setup-2', 'Default'),
        request('setup-3', 'Deploys'),
      ],
    })

    const banner = card('Pending requests')
    expect(banner.querySelector('h3')!.textContent).toBe('4 pending requests')
    // A heavier rule than the row dividers sets the heading apart.
    expect(banner.querySelector('h3')!.parentElement!.className).toContain('border-b-[1.5px]')
    const items = banner.querySelectorAll('li')
    expect(items).toHaveLength(3)
    expect(items[0].textContent).toBe(
      'Deploysupdate-1 targetCredential update · Expires in 2 daysReview'
    )
    expect(items[0].querySelector('a')!.getAttribute('href')).toBe(
      '/acme/requests?request=update-1'
    )
    // Review is an amber link, always visible, so the list is not a column of buttons.
    const review = items[0].querySelector('a button')!
    expect(review.textContent).toBe('Review')
    expect(review.className).toContain('text-amber-700')
    expect(review.className).not.toContain('rounded-full')
    expect(items[0].innerHTML).not.toContain('opacity-0')

    // The rest are a click away, in their Workflows.
    const viewAll = banner.querySelector<HTMLButtonElement>(
      'button[aria-label="View all pending requests"]'
    )!
    // Amber like the rest of the box; the summary cards keep the emerald link.
    expect(viewAll.className).toContain('text-amber-700')
    expect(
      card('Tokens').querySelector('button[aria-label="View all Tokens"]')!.className
    ).toContain('text-emerald-500')
    await act(async () => viewAll.click())
    expect(onOpenTab).toHaveBeenLastCalledWith('Workflows')
  })

  test('shows every request without a View all when three or fewer wait', async () => {
    await render({ pendingRequests: [request('setup-1', 'Default')] })

    const banner = card('Pending requests')
    expect(banner.querySelector('h3')!.textContent).toBe('1 pending request')
    expect(banner.querySelectorAll('li')).toHaveLength(1)
    expect(banner.querySelector('button[aria-label="View all pending requests"]')).toBeNull()
  })

  test('hides the banner when nothing is pending', async () => {
    await render()

    expect(container.querySelector('section[aria-label="Pending requests"]')).toBeNull()
  })

  describe('prompts to try', () => {
    const box = () => card('Try this in your Agent')
    const tabs = () => Array.from(box().querySelectorAll<HTMLElement>('[role="tab"]'))
    // The panels of the other tabs stay in the page, empty.
    const panel = () =>
      Array.from(box().querySelectorAll('[role="tabpanel"]')).find((item) => item.textContent)!
    const open = async (name: string) =>
      act(async () =>
        tabs()
          .find((tab) => tab.textContent!.startsWith(name))!
          .click()
      )

    test('opens on the canary check, marked as the one to try first', async () => {
      await render()

      expect(tabs().map((tab) => tab.textContent)).toEqual([
        'Canary testTry this first',
        'Connect Phase apps',
        'Connect third-party services',
      ])
      expect(tabs()[0].getAttribute('aria-selected')).toBe('true')
      expect(panel().textContent).toContain(PHASE_CANARY_PROMPT)
    })

    test("ends the canary check with a link to this Agent's logs, and no other prompt with one", async () => {
      await render()

      const links = () =>
        Array.from(panel().querySelectorAll('a')).map((link) => [
          link.textContent,
          link.getAttribute('href'),
        ])
      expect(links()).toEqual([['See it in Logs', '/acme/agents/agent-1/logs']])
      expect(panel().textContent!.endsWith('See it in Logs')).toBe(true)

      await open('Connect Phase apps')
      expect(links()).toEqual([])
    })

    test('never says what the canary is replaced with', async () => {
      await render()

      expect(box().textContent).not.toContain('phase_interceptor_working')
      expect(box().textContent).not.toMatch(/decoy/i)
    })

    test('shows one prompt at a time, and copies the one on show', async () => {
      await render()
      await open('Connect Phase apps')

      expect(panel().textContent).toContain(PHASE_APP_PROMPT)
      expect(panel().textContent).not.toContain(PHASE_CANARY)
      expect(box().textContent).toContain(`stub-copy:${PHASE_APP_PROMPT}`)

      await open('Connect third-party services')
      expect(box().textContent).toContain(`stub-copy:${THIRD_PARTY_PROMPT}`)
    })

    test('comes before the summary until the Agent has connected, after it from then on', async () => {
      const order = () =>
        Array.from(container.querySelectorAll('section[aria-label]')).map((section) =>
          section.getAttribute('aria-label')
        )

      await render()
      expect(order()).toEqual(['Try this in your Agent', 'Workflows', 'Tokens', 'Members'])

      await render({ seen: true })
      expect(order()).toEqual(['Workflows', 'Tokens', 'Members', 'Try this in your Agent'])
    })
  })

  test('says when tokens and members are restricted, without querying members', async () => {
    await render({ canReadTokens: false, canReadMembers: false })

    expect(card('Tokens').textContent).toContain('Token details are restricted for your role.')
    expect(card('Tokens').querySelector('h3')!.textContent).toBe('Tokens')
    expect(card('Members').textContent).toContain('Members are restricted for your role.')
    expect((useQuery as jest.Mock).mock.calls[0][1]).toMatchObject({ skip: true })
  })
})
