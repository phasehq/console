/**
 * The optional human check. The backend says at runtime whether it's on (it is
 * only when the instance has keys for a provider) and how to render it.
 * Everything provider-specific lives in components/common/humanCheck/.
 */

export type HumanCheckConfig =
  | { enabled: false }
  | { enabled: true; provider: 'turnstile'; siteKey: string; passed: boolean }

// One per gated endpoint, matching the backend (api/utils/human_check). A token
// is only accepted by the endpoint whose action it was issued for.
export const HUMAN_CHECK_ACTIONS = {
  emailCheck: 'email_check',
  register: 'register',
  login: 'login',
  resendVerification: 'resend_verification',
  createOrganisation: 'create_organisation',
  lockboxOpen: 'lockbox_open',
} as const

export type HumanCheckAction = (typeof HUMAN_CHECK_ACTIONS)[keyof typeof HUMAN_CHECK_ACTIONS]

// Error codes from gated endpoints: REST bodies use lower case, GraphQL upper
export const HUMAN_CHECK_REQUIRED = 'human_check_required'
export const HUMAN_CHECK_FAILED = 'human_check_failed'

// A pass lasts 30 minutes on the backend; stop relying on it a little sooner
const PASS_HINT_MS = 25 * 60 * 1000

const DISABLED: HumanCheckConfig = { enabled: false }

/** Adds the token to a request body, when there is one. */
export const humanCheckField = (token?: string) => (token ? { humanCheckToken: token } : {})

/** The human check error code in a failed request (axios, fetch or Apollo), if any. */
export const humanCheckErrorCode = (err: unknown): string | null => {
  const candidates: unknown[] = []
  const e = err as any
  candidates.push(e?.code, e?.response?.data?.code)
  for (const gqlError of e?.graphQLErrors ?? []) candidates.push(gqlError?.extensions?.code)
  for (const code of candidates) {
    if (typeof code !== 'string') continue
    const normalised = code.toLowerCase()
    if (normalised === HUMAN_CHECK_REQUIRED || normalised === HUMAN_CHECK_FAILED) return normalised
  }
  return null
}

/** An error from the check itself rather than from the request it guards. */
export class HumanCheckError extends Error {
  code = HUMAN_CHECK_FAILED
}

export const isHumanCheckError = (err: unknown) =>
  err instanceof HumanCheckError || humanCheckErrorCode(err) !== null

// --- Shared state: the config (fetched once per page load) and the pass hint ---

type State = { config: HumanCheckConfig | null; passMarkedAt: number }

let state: State = { config: null, passMarkedAt: 0 }
let configRequest: Promise<HumanCheckConfig> | null = null
const listeners = new Set<() => void>()

const setState = (next: Partial<State>) => {
  state = { ...state, ...next }
  listeners.forEach((listener) => listener())
}

const parseConfig = (value: any): HumanCheckConfig =>
  value?.enabled === true && value.provider === 'turnstile' && typeof value.siteKey === 'string'
    ? { enabled: true, provider: 'turnstile', siteKey: value.siteKey, passed: !!value.passed }
    : DISABLED

/**
 * Fetches the config, or returns the one already fetched. If it can't be
 * fetched, the check is treated as off; gated endpoints then answer with an
 * error code, which makes callers fetch it again (`refresh`).
 */
export const loadHumanCheckConfig = (refresh = false): Promise<HumanCheckConfig> => {
  if (refresh) configRequest = null
  if (!configRequest) {
    configRequest = fetch(`${process.env.NEXT_PUBLIC_BACKEND_API_BASE}/auth/config/`, {
      credentials: 'include',
      cache: 'no-store',
    })
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
      .then((data) => parseConfig(data?.humanCheck))
      .catch(() => {
        configRequest = null
        return DISABLED
      })
      .then((config) => {
        setState({ config })
        return config
      })
  }
  return configRequest
}

/** Notes that this session just passed the check, so a pass can be relied on. */
export const markHumanCheckPassed = () => setState({ passMarkedAt: Date.now() })

/** Forgets the pass hint, after the backend asked for the check again. */
export const clearHumanCheckPassHint = () =>
  setState({
    passMarkedAt: 0,
    config: state.config?.enabled ? { ...state.config, passed: false } : state.config,
  })

/** Whether this session is likely to hold a pass. Only a hint: the backend decides. */
export const hasPassHint = (current: State = state) =>
  (current.config?.enabled === true && current.config.passed) ||
  Date.now() - current.passMarkedAt < PASS_HINT_MS

// For useSyncExternalStore. This module has no React import, so the server can use it too.
export const subscribeHumanCheckState = (listener: () => void) => {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export const getHumanCheckState = () => state

/** For tests. */
export const resetHumanCheckState = () => {
  configRequest = null
  state = { config: null, passMarkedAt: 0 }
}
