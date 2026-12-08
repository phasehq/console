import React, { act, useEffect } from 'react'
import { createRoot, Root } from 'react-dom/client'

jest.mock('framer-motion', () => {
  const React = require('react')
  return {
    motion: {
      div: ({ children, animate, initial, transition, style, ...rest }: any) =>
        React.createElement(
          'div',
          { ...rest, 'data-visible': String(animate?.opacity === 1) },
          children
        ),
    },
  }
})
jest.mock('@/components/common/humanCheck/turnstile', () => ({
  turnstile: { render: jest.fn() },
}))

import { HumanCheck } from '@/components/common/humanCheck/HumanCheck'
import { turnstile } from '@/components/common/humanCheck/turnstile'
import type { HumanCheckEvents } from '@/components/common/humanCheck/types'
import { HumanCheckControl, HUMAN_CHECK_MESSAGES, useHumanCheck } from '@/hooks/useHumanCheck'
import {
  HUMAN_CHECK_ACTIONS,
  HumanCheckAction,
  isHumanCheckError,
  resetHumanCheckState,
} from '@/utils/humanCheck'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const mockedRender = turnstile.render as jest.Mock

type Widget = { events: HumanCheckEvents; options: any; reset: jest.Mock; remove: jest.Mock }
let widgets: Widget[] = []

const ENABLED = { enabled: true, provider: 'turnstile', siteKey: 'site-key', passedActions: [] }
// What the backend lists for a session that signed in a moment ago
const SIGNED_IN_PASS = ['create_organisation', 'email_check', 'login']

const mockConfig = (humanCheck: object) => {
  ;(globalThis as any).fetch = jest.fn(() =>
    Promise.resolve({ ok: true, json: () => Promise.resolve({ humanCheck }) })
  )
}

const flush = async () => {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve()
  })
}

let container: HTMLDivElement
let root: Root
let control: HumanCheckControl

const Harness = ({ action, fresh }: { action: HumanCheckAction; fresh?: boolean }) => {
  const latest = useHumanCheck(action, { requireFreshToken: fresh })
  useEffect(() => {
    control = latest
  })
  return <HumanCheck control={latest} className="pb-4" />
}

const mount = async (action: HumanCheckAction = HUMAN_CHECK_ACTIONS.emailCheck, fresh = false) => {
  await act(async () => {
    root.render(<Harness action={action} fresh={fresh} />)
  })
  await flush()
}

const latestWidget = () => widgets[widgets.length - 1]

const answer = (code: string) => Object.assign(new Error(code), { response: { data: { code } } })

beforeEach(() => {
  resetHumanCheckState()
  widgets = []
  mockedRender.mockReset()
  mockedRender.mockImplementation(async (_el: HTMLElement, options: any) => {
    const widget = { events: options.events, options, reset: jest.fn(), remove: jest.fn() }
    widgets.push(widget)
    return widget
  })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

describe('when the check is off', () => {
  it('renders nothing, loads no provider and sends no token', async () => {
    mockConfig({ enabled: false })
    await mount()
    expect(container.innerHTML).toBe('')
    expect(mockedRender).not.toHaveBeenCalled()

    const request = jest.fn((token?: string) => Promise.resolve(token))
    let result: unknown
    await act(async () => {
      result = await control.protect(request)
    })
    expect(request).toHaveBeenCalledWith(undefined)
    expect(result).toBeUndefined()
  })

  it('treats a config that fails to load as off', async () => {
    ;(globalThis as any).fetch = jest.fn(() => Promise.reject(new Error('offline')))
    await mount()
    expect(mockedRender).not.toHaveBeenCalled()
  })
})

describe('when the check is on', () => {
  beforeEach(() => mockConfig(ENABLED))

  it('renders the widget for the action, invisible until interaction is needed', async () => {
    await mount(HUMAN_CHECK_ACTIONS.emailCheck)
    expect(mockedRender).toHaveBeenCalledTimes(1)
    const options = latestWidget().options
    expect(options.siteKey).toBe('site-key')
    expect(options.action).toBe('email_check')
    expect(options.theme).toBe('dark')

    const wrapper = container.querySelector('[data-testid="human-check"]')!
    expect(wrapper.getAttribute('data-visible')).toBe('false')

    act(() => latestWidget().events.onInteractive())
    expect(wrapper.getAttribute('data-visible')).toBe('true')
  })

  it('says to hold the submit button only while the visitor has to complete the check', async () => {
    await mount()
    // Running invisibly: nothing to wait for
    expect(control.awaitingVisitor).toBe(false)

    act(() => latestWidget().events.onInteractive())
    expect(control.awaitingVisitor).toBe(true)

    act(() => latestWidget().events.onToken('t'))
    expect(control.awaitingVisitor).toBe(false)

    // A used token starts a new check, which may need the visitor again
    await act(async () => {
      await control.protect(() => Promise.resolve('ok'))
    })
    await mount(HUMAN_CHECK_ACTIONS.register, true)
    act(() => latestWidget().events.onInteractive())
    expect(control.awaitingVisitor).toBe(true)
    act(() => latestWidget().events.onToken('t2'))
    act(() => latestWidget().events.onExpired())
    expect(control.awaitingVisitor).toBe(true)

    // A failure holds it until the visitor presses "Try again"
    act(() => latestWidget().events.onError())
    expect(control.awaitingVisitor).toBe(true)
    act(() => control.retry())
    expect(control.awaitingVisitor).toBe(false)
  })

  it('sends the token with the request, then starts a new check', async () => {
    await mount()
    act(() => latestWidget().events.onToken('token-1'))

    const request = jest.fn((token?: string) => Promise.resolve({ ok: token }))
    await act(async () => {
      await control.protect(request)
    })
    expect(request).toHaveBeenCalledWith('token-1')
    expect(latestWidget().reset).toHaveBeenCalled()
  })

  it('waits for the token if the visitor submits before it is ready', async () => {
    await mount()
    const request = jest.fn((token?: string) => Promise.resolve(token))
    let pending!: Promise<unknown>
    act(() => {
      pending = control.protect(request)
    })
    await flush()
    expect(request).not.toHaveBeenCalled()

    act(() => latestWidget().events.onToken('late-token'))
    await act(async () => {
      await pending
    })
    expect(request).toHaveBeenCalledWith('late-token')
  })

  it('does not reuse an expired token', async () => {
    await mount()
    act(() => latestWidget().events.onToken('old'))
    act(() => latestWidget().events.onExpired())

    const request = jest.fn((token?: string) => Promise.resolve(token))
    let pending!: Promise<unknown>
    act(() => {
      pending = control.protect(request)
    })
    await flush()
    expect(request).not.toHaveBeenCalled()
    act(() => latestWidget().events.onToken('new'))
    await act(async () => {
      await pending
    })
    expect(request).toHaveBeenCalledWith('new')
  })

  it('after passing, endpoints that accept a pass no longer show the check', async () => {
    await mount(HUMAN_CHECK_ACTIONS.emailCheck)
    act(() => latestWidget().events.onToken('t'))
    await act(async () => {
      await control.protect(() => Promise.resolve('ok'))
    })
    await flush()
    expect(latestWidget().remove).toHaveBeenCalled()
    expect(container.querySelector('[data-testid="human-check"]')).toBeNull()

    const request = jest.fn((token?: string) => Promise.resolve(token))
    await act(async () => {
      await control.protect(request)
    })
    expect(request).toHaveBeenCalledWith(undefined)
  })

  it('a fresh-token endpoint keeps the check even with a pass', async () => {
    mockConfig({ ...ENABLED, passedActions: [...SIGNED_IN_PASS, 'resend_verification'] })
    await mount(HUMAN_CHECK_ACTIONS.register, true)
    expect(mockedRender).toHaveBeenCalledTimes(1)
    act(() => latestWidget().events.onToken('fresh'))
    const request = jest.fn((token?: string) => Promise.resolve(token))
    await act(async () => {
      await control.protect(request)
    })
    expect(request).toHaveBeenCalledWith('fresh')
  })

  it('with a pass, shows no check, and brings it back if the pass has run out', async () => {
    mockConfig({ ...ENABLED, passedActions: SIGNED_IN_PASS })
    await mount(HUMAN_CHECK_ACTIONS.login)
    expect(mockedRender).not.toHaveBeenCalled()

    const request = jest
      .fn()
      .mockRejectedValueOnce(answer('human_check_required'))
      .mockResolvedValueOnce('logged in')
    let pending!: Promise<unknown>
    act(() => {
      pending = control.protect(request)
    })
    await flush()
    expect(request).toHaveBeenNthCalledWith(1, undefined)
    expect(mockedRender).toHaveBeenCalledTimes(1)

    act(() => latestWidget().events.onToken('retry-token'))
    let result: unknown
    await act(async () => {
      result = await pending
    })
    expect(request).toHaveBeenNthCalledWith(2, 'retry-token')
    expect(result).toBe('logged in')

    // The new pass covers the next request, so the check goes away again
    await flush()
    expect(latestWidget().remove).toHaveBeenCalled()
    expect(container.querySelector('[data-testid="human-check"]')).toBeNull()
  })

  it('a pass covers only the actions in its group', async () => {
    await mount(HUMAN_CHECK_ACTIONS.emailCheck)
    act(() => latestWidget().events.onToken('t'))
    await act(async () => {
      await control.protect(() => Promise.resolve('ok'))
    })
    await flush()
    expect(mockedRender).toHaveBeenCalledTimes(1)

    // Login shares the email check's pass
    await mount(HUMAN_CHECK_ACTIONS.login)
    expect(mockedRender).toHaveBeenCalledTimes(1)
    expect(container.querySelector('[data-testid="human-check"]')).toBeNull()

    // Opening a lockbox doesn't
    await mount(HUMAN_CHECK_ACTIONS.lockboxOpen)
    expect(mockedRender).toHaveBeenCalledTimes(2)
    expect(latestWidget().options.action).toBe('lockbox_open')
  })

  it('a pass from the backend covers only the actions it lists', async () => {
    mockConfig({ ...ENABLED, passedActions: SIGNED_IN_PASS })
    await mount(HUMAN_CHECK_ACTIONS.lockboxOpen)
    expect(mockedRender).toHaveBeenCalledTimes(1)
  })

  it('a refused request does not count as a pass', async () => {
    await mount(HUMAN_CHECK_ACTIONS.emailCheck)
    act(() => latestWidget().events.onToken('t'))
    const tooMany = Object.assign(new Error('429'), { response: { status: 429, data: {} } })
    await act(async () => {
      await control.protect(() => Promise.reject(tooMany)).catch(() => null)
    })
    await flush()
    // Still rendered, ready with a new token for the next attempt
    expect(latestWidget().remove).not.toHaveBeenCalled()
    act(() => latestWidget().events.onToken('next'))
    const request = jest.fn((token?: string) => Promise.resolve(token))
    await act(async () => {
      await control.protect(request)
    })
    expect(request).toHaveBeenCalledWith('next')
  })

  it('a failed login ends the pass, so the next attempt sends a token', async () => {
    mockConfig({ ...ENABLED, passedActions: SIGNED_IN_PASS })
    await mount(HUMAN_CHECK_ACTIONS.login)
    expect(mockedRender).not.toHaveBeenCalled()

    const wrongPassword = Object.assign(new Error('401'), {
      response: { status: 401, data: { error: 'Invalid email or password.' } },
    })
    const first = jest.fn().mockRejectedValue(wrongPassword)
    await act(async () => {
      await control.protect(first).catch(() => null)
    })
    await flush()
    expect(first).toHaveBeenCalledWith(undefined)
    // The check is back at once, for the next attempt
    expect(mockedRender).toHaveBeenCalledTimes(1)

    act(() => latestWidget().events.onToken('t'))
    const second = jest.fn((token?: string) => Promise.resolve(token))
    await act(async () => {
      await control.protect(second)
    })
    expect(second).toHaveBeenCalledWith('t')
  })

  it('renders the widget for a token when the pass hint ran out since the last render', async () => {
    await mount(HUMAN_CHECK_ACTIONS.emailCheck)
    act(() => latestWidget().events.onToken('t'))
    await act(async () => {
      await control.protect(() => Promise.resolve('ok'))
    })
    await flush()
    expect(container.querySelector('[data-testid="human-check"]')).toBeNull()

    // Later, with nothing re-rendering in between
    const now = Date.now()
    const clock = jest.spyOn(Date, 'now').mockReturnValue(now + 26 * 60 * 1000)
    try {
      const request = jest.fn((token?: string) => Promise.resolve(token))
      let pending!: Promise<unknown>
      act(() => {
        pending = control.protect(request)
      })
      await flush()
      expect(mockedRender).toHaveBeenCalledTimes(2)
      act(() => latestWidget().events.onToken('fresh'))
      await act(async () => {
        await pending
      })
      expect(request).toHaveBeenCalledWith('fresh')
    } finally {
      clock.mockRestore()
    }
  })

  it('retries once with a fresh token when a token is refused, then shows a message', async () => {
    await mount()
    act(() => latestWidget().events.onToken('t1'))
    const request = jest.fn().mockRejectedValue(answer('human_check_failed'))

    let pending!: Promise<unknown>
    act(() => {
      pending = control.protect(request).catch((err) => err)
    })
    await flush()
    act(() => latestWidget().events.onToken('t2'))
    let error: unknown
    await act(async () => {
      error = await pending
    })

    expect(request).toHaveBeenCalledTimes(2)
    expect(request).toHaveBeenNthCalledWith(2, 't2')
    expect(isHumanCheckError(error)).toBe(true)
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      HUMAN_CHECK_MESSAGES.rejected
    )

    // The widget starts a new check at once; the message stays until the next
    // attempt, and the button is held while the new check needs the visitor
    expect(control.awaitingVisitor).toBe(false)
    act(() => latestWidget().events.onInteractive())
    expect(control.awaitingVisitor).toBe(true)
    act(() => latestWidget().events.onToken('t3'))
    expect(control.awaitingVisitor).toBe(false)
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      HUMAN_CHECK_MESSAGES.rejected
    )
  })

  it('passes other errors through without retrying', async () => {
    await mount()
    act(() => latestWidget().events.onToken('t'))
    const request = jest.fn().mockRejectedValue(answer('wrong_password'))
    let error: unknown
    await act(async () => {
      error = await control.protect(request).catch((err) => err)
    })
    expect(request).toHaveBeenCalledTimes(1)
    expect(isHumanCheckError(error)).toBe(false)
  })

  it('shows a widget failure with "Try again", which resets the widget', async () => {
    await mount()
    act(() => latestWidget().events.onError())

    const alert = container.querySelector('[role="alert"]')!
    expect(alert.textContent).toContain(HUMAN_CHECK_MESSAGES.widgetFailed)
    expect(
      container.querySelector('[data-testid="human-check"]')!.getAttribute('data-visible')
    ).toBe('true')

    // Submitting now fails at once instead of waiting
    const request = jest.fn()
    let error: unknown
    await act(async () => {
      error = await control.protect(request).catch((err) => err)
    })
    expect(request).not.toHaveBeenCalled()
    expect(isHumanCheckError(error)).toBe(true)

    const tryAgain = Array.from(alert.querySelectorAll('button')).find(
      (b) => b.textContent === 'Try again'
    )!
    act(() => tryAgain.click())
    expect(latestWidget().reset).toHaveBeenCalled()
    expect(container.querySelector('[role="alert"]')).toBeNull()
  })

  it('shows a message when the provider fails to load, and retries rendering', async () => {
    mockedRender.mockRejectedValueOnce(new Error('blocked'))
    await mount()
    const alert = container.querySelector('[role="alert"]')!
    expect(alert.textContent).toContain(HUMAN_CHECK_MESSAGES.loadFailed)

    act(() => (alert.querySelector('button') as HTMLButtonElement).click())
    await flush()
    expect(mockedRender).toHaveBeenCalledTimes(2)
  })
})
