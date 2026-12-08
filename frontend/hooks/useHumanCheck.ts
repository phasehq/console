import { useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ThemeContext } from '@/contexts/themeContext'
import { turnstile } from '@/components/common/humanCheck/turnstile'
import type { HumanCheckProvider, HumanCheckWidget } from '@/components/common/humanCheck/types'
import {
  HumanCheckAction,
  HumanCheckError,
  clearHumanCheckPassHint,
  getHumanCheckState,
  hasPassHint,
  humanCheckErrorCode,
  loadHumanCheckConfig,
  markHumanCheckPassed,
  subscribeHumanCheckState,
} from '@/utils/humanCheck'

const PROVIDERS: Record<string, HumanCheckProvider> = { turnstile }

export const HUMAN_CHECK_MESSAGES = {
  widgetFailed: "We couldn't verify that you're human.",
  loadFailed: "The security check couldn't load.",
  rejected: "We couldn't complete the security check. Please try again.",
}

export type HumanCheckControl = {
  /** The widget is rendered (though it stays invisible unless the visitor must interact) */
  active: boolean
  /** The widget or a message is showing */
  visible: boolean
  /**
   * The check needs the visitor before a request can go: they must complete the
   * widget (e.g. tick a checkbox), or press "Try again" after it failed. Disable
   * the submit button meanwhile, or a request would wait on the check with no
   * sign of why, or be refused at once.
   */
  awaitingVisitor: boolean
  message: string | null
  /** Whether the message offers "Try again" */
  canRetry: boolean
  containerRef: (element: HTMLDivElement | null) => void
  retry: () => void
  /**
   * Runs a request that a gated endpoint answers, passing a token when one is
   * needed (undefined otherwise, including when the check is off). If the
   * endpoint asks for the check (a pass ran out, or a token was refused), gets a
   * fresh token and tries once more.
   */
  protect: <T>(request: (token?: string) => Promise<T>) => Promise<T>
}

type Waiter = { resolve: (token: string) => void; reject: (err: Error) => void }

/**
 * Drives one <HumanCheck> for one gated endpoint. `requireFreshToken` is for
 * endpoints that don't accept a session pass (registration).
 *
 * The <HumanCheck> it drives must stay rendered while `protect` may run.
 */
export const useHumanCheck = (
  action: HumanCheckAction,
  { requireFreshToken = false }: { requireFreshToken?: boolean } = {}
): HumanCheckControl => {
  const shared = useSyncExternalStore(
    subscribeHumanCheckState,
    getHumanCheckState,
    getHumanCheckState
  )
  const { resolvedTheme } = useContext(ThemeContext)

  const [forced, setForced] = useState(false)
  const [interactive, setInteractive] = useState(false)
  // A token is ready for the next request, or was just used by one
  const [solved, setSolved] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [canRetry, setCanRetry] = useState(false)
  const [container, setContainer] = useState<HTMLDivElement | null>(null)
  const [renderKey, setRenderKey] = useState(0)

  const widgetRef = useRef<HumanCheckWidget | null>(null)
  const tokenRef = useRef<string | null>(null)
  const failedRef = useRef(false)
  const waitersRef = useRef<Waiter[]>([])

  useEffect(() => {
    loadHumanCheckConfig()
  }, [])

  const config = shared.config
  const siteKey = config?.enabled ? config.siteKey : null
  const provider = config?.enabled ? config.provider : null
  const active = !!siteKey && (requireFreshToken || forced || !hasPassHint(action, shared))

  const rejectWaiters = useCallback(() => {
    const waiters = waitersRef.current
    waitersRef.current = []
    waiters.forEach((waiter) => waiter.reject(new HumanCheckError('Human check failed')))
  }, [])

  const fail = useCallback(
    (text: string) => {
      tokenRef.current = null
      setSolved(false)
      failedRef.current = true
      setMessage(text)
      setCanRetry(true)
      rejectWaiters()
    },
    [rejectWaiters]
  )

  useEffect(() => {
    if (!active || !container || !siteKey || !provider) return

    let cancelled = false
    let widget: HumanCheckWidget | null = null
    failedRef.current = false

    PROVIDERS[provider]
      .render(container, {
        siteKey,
        action,
        theme: resolvedTheme,
        events: {
          onToken: (token) => {
            if (cancelled) return
            setSolved(true)
            // A new token clears a widget failure, but not a refusal from the server
            if (failedRef.current) {
              failedRef.current = false
              setMessage(null)
              setCanRetry(false)
            }
            const waiter = waitersRef.current.shift()
            if (waiter) waiter.resolve(token)
            else tokenRef.current = token
          },
          onExpired: () => {
            tokenRef.current = null
            setSolved(false)
          },
          onError: () => {
            if (!cancelled) fail(HUMAN_CHECK_MESSAGES.widgetFailed)
          },
          onInteractive: () => {
            if (!cancelled) setInteractive(true)
          },
        },
      })
      .then((rendered) => {
        if (cancelled) rendered.remove()
        else widget = widgetRef.current = rendered
      })
      .catch(() => {
        if (!cancelled) fail(HUMAN_CHECK_MESSAGES.loadFailed)
      })

    return () => {
      cancelled = true
      widget?.remove()
      widgetRef.current = null
      tokenRef.current = null
      setInteractive(false)
      setSolved(false)
      rejectWaiters()
    }
  }, [active, container, siteKey, provider, action, resolvedTheme, renderKey, fail, rejectWaiters])

  const getToken = useCallback((): Promise<string> => {
    if (failedRef.current) return Promise.reject(new HumanCheckError('Human check failed'))
    const token = tokenRef.current
    if (token) {
      tokenRef.current = null
      return Promise.resolve(token)
    }
    return new Promise<string>((resolve, reject) => waitersRef.current.push({ resolve, reject }))
  }, [])

  // A token can be used once: start a new check for the next attempt
  const renew = useCallback(() => {
    tokenRef.current = null
    setInteractive(false)
    setSolved(false)
    widgetRef.current?.reset()
  }, [])

  const retry = useCallback(() => {
    setMessage(null)
    setCanRetry(false)
    failedRef.current = false
    tokenRef.current = null
    setInteractive(false)
    setSolved(false)
    if (widgetRef.current) widgetRef.current.reset()
    else setRenderKey((key) => key + 1)
  }, [])

  const protect = useCallback(
    async <T>(request: (token?: string) => Promise<T>): Promise<T> => {
      // A pass covers the endpoints in its group, so they can hide the check again
      const passed = () => {
        markHumanCheckPassed(action)
        setForced(false)
      }
      const attempt = async (withToken: boolean) => {
        const token = withToken ? await getToken() : undefined
        try {
          const result = await request(token)
          if (token) passed()
          return result
        } catch (err) {
          // The server refused the request itself (a wrong password, a rate
          // limit). Don't count on a pass for the next attempt: a failed login
          // ends it, and a refusal may come before the token was checked.
          const e = err as any
          const answered =
            !!e?.response || !!e?.graphQLErrors?.length || typeof e?.status === 'number'
          if (answered && !humanCheckErrorCode(err)) clearHumanCheckPassHint(action)
          throw err
        } finally {
          if (token) renew()
        }
      }

      let current = await loadHumanCheckConfig()
      const needsToken = current.enabled && (requireFreshToken || !hasPassHint(action))
      // Render the widget if it isn't already (the hint can run out after the
      // last render), so the token this waits for arrives
      if (needsToken) setForced(true)
      // A failed widget keeps its message and "Try again" until reset
      if (!failedRef.current) {
        setMessage(null)
        setCanRetry(false)
      }

      try {
        return await attempt(needsToken)
      } catch (err) {
        // The widget's own failures already show a message with "Try again"
        if (err instanceof HumanCheckError || !humanCheckErrorCode(err)) throw err

        // The pass ran out or the token was refused: once more, with a fresh token
        if (!current.enabled) current = await loadHumanCheckConfig(true)
        if (!current.enabled) throw err
        clearHumanCheckPassHint(action)
        setForced(true)
        try {
          return await attempt(true)
        } catch (retryErr) {
          if (!(retryErr instanceof HumanCheckError) && humanCheckErrorCode(retryErr)) {
            setMessage(HUMAN_CHECK_MESSAGES.rejected)
          }
          throw retryErr
        }
      }
    },
    [action, getToken, renew, requireFreshToken]
  )

  return {
    active,
    visible: active && (interactive || !!message),
    // Only a widget failure offers "Try again"; after a refusal from the server
    // the widget renews, and may need the visitor again
    awaitingVisitor: active && (canRetry || (interactive && !solved)),
    message,
    canRetry,
    containerRef: setContainer,
    retry,
    protect,
  }
}
