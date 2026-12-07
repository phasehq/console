import type { HumanCheckProvider } from '@/components/common/humanCheck/types'

// The script is loaded once per page, so each test gets a fresh module
let turnstile: HumanCheckProvider
beforeEach(() => {
  jest.isolateModules(() => {
    turnstile = require('@/components/common/humanCheck/turnstile').turnstile
  })
})

const SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

const events = () => ({
  onToken: jest.fn(),
  onExpired: jest.fn(),
  onError: jest.fn(),
  onInteractive: jest.fn(),
})

const sizedContainer = (width: number) => {
  const el = document.createElement('div')
  Object.defineProperty(el, 'clientWidth', { value: width })
  return el
}

describe('turnstile provider', () => {
  afterEach(() => {
    delete window.turnstile
    document.head.querySelectorAll('script').forEach((s) => s.remove())
  })

  it('adds no script until a widget is rendered', () => {
    expect(document.head.querySelector(`script[src="${SCRIPT}"]`)).toBeNull()
  })

  it('loads the script once, then renders in managed, interaction-only mode', async () => {
    const api = { render: jest.fn(() => 'widget-1'), reset: jest.fn(), remove: jest.fn() }
    const pending = turnstile.render(sizedContainer(340), {
      siteKey: 'site-key',
      action: 'email_check',
      theme: 'light',
      events: events(),
    })

    const script = document.head.querySelector(`script[src="${SCRIPT}"]`) as HTMLScriptElement
    expect(script).not.toBeNull()
    window.turnstile = api
    script.onload?.(new Event('load'))

    const widget = await pending
    const options = (api.render.mock.calls[0] as any[])[1]
    expect(options).toMatchObject({
      sitekey: 'site-key',
      action: 'email_check',
      theme: 'light',
      size: 'flexible',
      appearance: 'interaction-only',
      'refresh-expired': 'auto',
    })
    widget.reset()
    widget.remove()
    expect(api.reset).toHaveBeenCalledWith('widget-1')
    expect(api.remove).toHaveBeenCalledWith('widget-1')
  })

  it('uses the compact size, centred, where flexible would not fit', async () => {
    const api = { render: jest.fn(() => 'w'), reset: jest.fn(), remove: jest.fn() }
    window.turnstile = api
    const narrow = sizedContainer(260)
    await turnstile.render(narrow, {
      siteKey: 'k',
      action: 'lockbox_open',
      theme: 'dark',
      events: events(),
    })
    expect((api.render.mock.calls[0] as any[])[1].size).toBe('compact')
    expect(narrow.style.display).toBe('flex')
    expect(narrow.style.justifyContent).toBe('center')

    const wide = sizedContainer(340)
    await turnstile.render(wide, { siteKey: 'k', action: 'login', theme: 'dark', events: events() })
    expect((api.render.mock.calls[1] as any[])[1].size).toBe('flexible')
    expect(wide.style.display).toBe('')
  })

  it('reports a script that fails to load, and can try again', async () => {
    const pending = turnstile.render(sizedContainer(340), {
      siteKey: 'k',
      action: 'login',
      theme: 'dark',
      events: events(),
    })
    const script = document.head.querySelector(`script[src="${SCRIPT}"]`) as HTMLScriptElement
    script.onerror?.(new Event('error'))
    await expect(pending).rejects.toThrow()

    turnstile.render(sizedContainer(340), {
      siteKey: 'k',
      action: 'login',
      theme: 'dark',
      events: events(),
    })
    expect(document.head.querySelectorAll(`script[src="${SCRIPT}"]`)).toHaveLength(1)
  })

  it('wires errors and timeouts to onError, marked as handled', async () => {
    const api = { render: jest.fn(() => 'w'), reset: jest.fn(), remove: jest.fn() }
    window.turnstile = api
    const handlers = events()
    await turnstile.render(sizedContainer(340), {
      siteKey: 'k',
      action: 'login',
      theme: 'dark',
      events: handlers,
    })
    const options = (api.render.mock.calls[0] as any[])[1]
    expect(options['error-callback']('600010')).toBe(true)
    options['timeout-callback']()
    expect(handlers.onError).toHaveBeenCalledTimes(2)
    options['before-interactive-callback']()
    expect(handlers.onInteractive).toHaveBeenCalled()
  })
})
