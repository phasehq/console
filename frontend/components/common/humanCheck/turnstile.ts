/**
 * Cloudflare Turnstile, the first provider behind <HumanCheck>. Its script is
 * only loaded when a widget is first rendered, which only happens when the
 * backend says the check is on.
 */

import type { HumanCheckProvider } from './types'

const SCRIPT_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'

// Turnstile's flexible size needs at least this much width
const MIN_FLEXIBLE_WIDTH = 300

type TurnstileOptions = {
  sitekey: string
  action: string
  theme: 'light' | 'dark'
  size: 'flexible' | 'compact'
  appearance: 'interaction-only'
  execution: 'render'
  retry: 'never'
  'refresh-expired': 'auto'
  'response-field': boolean
  callback: (token: string) => void
  'error-callback': (code: string) => boolean
  'expired-callback': () => void
  'timeout-callback': () => void
  'before-interactive-callback': () => void
  'after-interactive-callback': () => void
}

type Turnstile = {
  render: (container: HTMLElement, options: TurnstileOptions) => string | undefined
  reset: (widgetId: string) => void
  remove: (widgetId: string) => void
}

declare global {
  interface Window {
    turnstile?: Turnstile
  }
}

let scriptRequest: Promise<Turnstile> | null = null

const loadScript = (): Promise<Turnstile> => {
  if (window.turnstile) return Promise.resolve(window.turnstile)
  if (!scriptRequest) {
    scriptRequest = new Promise<Turnstile>((resolve, reject) => {
      const script = document.createElement('script')
      script.src = SCRIPT_SRC
      script.async = true
      script.onload = () =>
        window.turnstile ? resolve(window.turnstile) : reject(new Error('Turnstile missing'))
      script.onerror = () => {
        script.remove()
        reject(new Error('Turnstile failed to load'))
      }
      document.head.appendChild(script)
    }).catch((err) => {
      scriptRequest = null // Allow a retry
      throw err
    })
  }
  return scriptRequest
}

export const turnstile: HumanCheckProvider = {
  async render(container, { siteKey, action, theme, events }) {
    const api = await loadScript()
    const size = container.clientWidth >= MIN_FLEXIBLE_WIDTH ? 'flexible' : 'compact'
    // The flexible widget fills the container; the compact one has a fixed size, so centre it
    container.style.display = size === 'compact' ? 'flex' : ''
    container.style.justifyContent = size === 'compact' ? 'center' : ''
    const widgetId = api.render(container, {
      sitekey: siteKey,
      action,
      theme,
      size,
      // Hidden unless the visitor has to interact
      appearance: 'interaction-only',
      execution: 'render',
      // Failures are shown with a "Try again" that resets the widget
      retry: 'never',
      'refresh-expired': 'auto',
      'response-field': false,
      callback: events.onToken,
      'error-callback': () => {
        events.onError()
        return true // Handled
      },
      'expired-callback': events.onExpired,
      'timeout-callback': events.onError,
      'before-interactive-callback': events.onInteractive,
      'after-interactive-callback': () => {},
    })
    if (!widgetId) throw new Error('Turnstile did not render')
    return {
      reset: () => api.reset(widgetId),
      remove: () => api.remove(widgetId),
    }
  },
}
