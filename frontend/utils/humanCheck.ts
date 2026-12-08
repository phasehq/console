/**
 * The optional human check. The backend says at runtime whether it's on (it is
 * only when the instance has keys for a provider) and how to render it.
 * Everything provider-specific lives in components/common/humanCheck/.
 */

export type HumanCheckConfig =
  | { enabled: false }
  | {
      enabled: true
      provider: 'turnstile'
      siteKey: string
      /** The actions this session's passes cover, as the backend saw it */
      passedActions: HumanCheckAction[]
    }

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

// A pass earned at one endpoint covers the others in its group, from the same
// client IP. Matches the backend's _PASS_GROUPS.
const PASS_GROUPS: Record<HumanCheckAction, string> = {
  email_check: 'sign_in',
  login: 'sign_in',
  create_organisation: 'sign_in',
  register: 'sign_up',
  resend_verification: 'sign_up',
  lockbox_open: 'lockbox',
}

const ACTIONS = Object.values(HUMAN_CHECK_ACTIONS) as HumanCheckAction[]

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

// passMarkedAt: when this page last saw a pass earned, per group
type State = { config: HumanCheckConfig | null; passMarkedAt: Record<string, number> }

let state: State = { config: null, passMarkedAt: {} }
let configRequest: Promise<HumanCheckConfig> | null = null
const listeners = new Set<() => void>()

const setState = (next: Partial<State>) => {
  state = { ...state, ...next }
  listeners.forEach((listener) => listener())
}

const parseConfig = (value: any): HumanCheckConfig =>
  value?.enabled === true && value.provider === 'turnstile' && typeof value.siteKey === 'string'
    ? {
        enabled: true,
        provider: 'turnstile',
        siteKey: value.siteKey,
        passedActions: Array.isArray(value.passedActions)
          ? ACTIONS.filter((action) => value.passedActions.includes(action))
          : [],
      }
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

/** Notes that this session just passed the check for `action`, so a pass can
 * be relied on for the actions in its group. */
export const markHumanCheckPassed = (action: HumanCheckAction) =>
  setState({ passMarkedAt: { ...state.passMarkedAt, [PASS_GROUPS[action]]: Date.now() } })

/** Forgets the pass hint for `action`'s group: the backend asked for the check
 * again, or a request failed in a way that ends the pass (a failed login). */
export const clearHumanCheckPassHint = (action: HumanCheckAction) => {
  const group = PASS_GROUPS[action]
  const config = state.config
  setState({
    passMarkedAt: { ...state.passMarkedAt, [group]: 0 },
    config: config?.enabled
      ? {
          ...config,
          passedActions: config.passedActions.filter((other) => PASS_GROUPS[other] !== group),
        }
      : config,
  })
}

/** Whether this session is likely to hold a pass for `action`. Only a hint: the backend decides. */
export const hasPassHint = (action: HumanCheckAction, current: State = state) =>
  (current.config?.enabled === true && current.config.passedActions.includes(action)) ||
  Date.now() - (current.passMarkedAt[PASS_GROUPS[action]] ?? 0) < PASS_HINT_MS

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
  state = { config: null, passMarkedAt: {} }
}
