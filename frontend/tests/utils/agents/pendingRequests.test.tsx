import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useQuery } from '@apollo/client'
import {
  useCanReadAgentRequests,
  usePendingAgentRequestCount,
  usePendingRequestFavicon,
  withPendingRequestCount,
} from '@/utils/agents/pendingRequests'

jest.mock('@/graphql/queries/agents/getPendingAgentRequestCount.gql', () => ({
  GetPendingAgentRequestCount: Symbol('GetPendingAgentRequestCount'),
}))
jest.mock('@apollo/client', () => ({
  ...jest.requireActual('@apollo/client'),
  useQuery: jest.fn(),
}))
jest.mock('@/contexts/organisationContext', () => {
  const activeOrganisation = { id: 'org-1', role: { permissions: '' } }
  return {
    mockActiveOrganisation: activeOrganisation,
    organisationContext: jest
      .requireActual<typeof React>('react')
      .createContext({ activeOrganisation }),
  }
})
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const setRequestPermissions = (actions: string[]) => {
  const { mockActiveOrganisation } = jest.requireMock('@/contexts/organisationContext')
  mockActiveOrganisation.role.permissions = JSON.stringify({
    permissions: { AgentRequests: actions },
    app_permissions: {},
    agent_permissions: {},
    global_access: false,
  })
}

describe('pending Agent request cues', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    ;(useQuery as jest.Mock).mockReturnValue({
      // The uncapped count of pending requests this member may resolve.
      data: { agentRequestQueue: { pendingCount: 2 } },
    })
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    document.head.querySelectorAll('link[rel="icon"]').forEach((link) => link.remove())
    jest.clearAllMocks()
  })

  const Count = ({ poll }: { poll?: boolean }) => <>{usePendingAgentRequestCount({ poll })}</>

  test('prefixes the tab title with the count only while requests wait', () => {
    expect(withPendingRequestCount('Apps · acme | Phase Console', 2)).toBe(
      '(2) Apps · acme | Phase Console'
    )
    expect(withPendingRequestCount('Apps · acme | Phase Console', 0)).toBe(
      'Apps · acme | Phase Console'
    )
  })

  test('the polling caller checks each minute, and pauses in a hidden tab as every query does', async () => {
    setRequestPermissions(['read'])

    await act(async () => root.render(<Count poll />))

    expect(container.textContent).toBe('2')
    const options = (useQuery as jest.Mock).mock.calls[0][1]
    expect(options).toMatchObject({ skip: false, pollInterval: 60_000 })
    // Left unset, so the client's own pause for hidden tabs applies.
    expect(options.skipPollAttempt).toBeUndefined()
  })

  describe('when its tab is shown again', () => {
    const refetch = jest.fn()
    const show = async (hidden: boolean) => {
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
      await act(async () => {
        document.dispatchEvent(new Event('visibilitychange'))
      })
    }

    beforeEach(() => {
      refetch.mockResolvedValue({})
      ;(useQuery as jest.Mock).mockReturnValue({
        data: { agentRequestQueue: { pendingCount: 2 } },
        refetch,
      })
    })
    afterEach(() => {
      delete (document as { hidden?: boolean }).hidden
    })

    test('the polling caller fetches the count once, and not when the tab is hidden', async () => {
      setRequestPermissions(['read'])
      await act(async () => root.render(<Count poll />))

      await show(true)
      expect(refetch).not.toHaveBeenCalled()
      await show(false)
      expect(refetch).toHaveBeenCalledTimes(1)
    })

    test('a failed fetch is left to the next poll', async () => {
      setRequestPermissions(['read'])
      refetch.mockRejectedValue(new Error('offline'))
      await act(async () => root.render(<Count poll />))

      await show(false)

      expect(refetch).toHaveBeenCalledTimes(1)
      expect(container.textContent).toBe('2')
    })

    test('callers that read the cache fetch nothing', async () => {
      setRequestPermissions(['read'])
      await act(async () => root.render(<Count />))

      await show(false)

      expect(refetch).not.toHaveBeenCalled()
    })

    test('a member who cannot read requests fetches nothing', async () => {
      setRequestPermissions([])
      await act(async () => root.render(<Count poll />))

      await show(false)

      expect(refetch).not.toHaveBeenCalled()
    })

    test('nothing is fetched once the caller is gone', async () => {
      setRequestPermissions(['read'])
      await act(async () => root.render(<Count poll />))
      await act(async () => root.render(<></>))

      await show(false)

      expect(refetch).not.toHaveBeenCalled()
    })
  })

  test('other callers read the cache without polling', async () => {
    setRequestPermissions(['read'])

    await act(async () => root.render(<Count />))

    expect(container.textContent).toBe('2')
    expect((useQuery as jest.Mock).mock.calls[0][1]).toMatchObject({
      fetchPolicy: 'cache-only',
      pollInterval: undefined,
    })
  })

  test('counts nothing while the queue is empty or still loading', async () => {
    setRequestPermissions(['read'])
    ;(useQuery as jest.Mock).mockReturnValue({ data: { agentRequestQueue: { pendingCount: 0 } } })
    await act(async () => root.render(<Count poll />))
    expect(container.textContent).toBe('0')
    ;(useQuery as jest.Mock).mockReturnValue({ data: undefined })
    await act(async () => root.render(<Count />))
    expect(container.textContent).toBe('0')
  })

  test('says who may open the Requests section', async () => {
    const Can = () => <>{String(useCanReadAgentRequests())}</>
    setRequestPermissions(['read'])
    await act(async () => root.render(<Can />))
    expect(container.textContent).toBe('true')

    setRequestPermissions([])
    await act(async () => root.render(<Can key="again" />))
    expect(container.textContent).toBe('false')
  })

  test('counts nothing for members who cannot read Agent requests', async () => {
    setRequestPermissions([])

    await act(async () => root.render(<Count poll />))

    expect(container.textContent).toBe('0')
    expect((useQuery as jest.Mock).mock.calls[0][1]).toMatchObject({ skip: true })
  })

  test('swaps in the favicon with a dot while requests wait, and restores it', async () => {
    const icon = document.createElement('link')
    icon.rel = 'icon'
    icon.type = 'image/svg+xml'
    icon.setAttribute('href', '/favicon.svg')
    document.head.appendChild(icon)
    const Favicon = ({ pending }: { pending: boolean }) => {
      usePendingRequestFavicon(pending)
      return null
    }

    await act(async () => root.render(<Favicon pending />))
    expect(icon.getAttribute('href')).toBe('/assets/images/favicon-attention.svg')

    await act(async () => root.render(<Favicon pending={false} />))
    expect(icon.getAttribute('href')).toBe('/favicon.svg')
  })
})
