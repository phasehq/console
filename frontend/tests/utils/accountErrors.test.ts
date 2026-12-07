import {
  ACCOUNT_DELETED_LOGIN_URL,
  accountErrorMessage,
  buildReauthUrl,
  isReauthError,
  knownErrorMessage,
  loginNotice,
  reauthRedirectUrl,
  registerReauthPromptListener,
  registerReauthState,
  requestReauthPrompt,
  REAUTH_URL,
} from '@/utils/accountErrors'

describe('accountErrorMessage', () => {
  test('maps known backend codes to user-facing copy', () => {
    expect(accountErrorMessage('identity_in_use')).toMatch(/already linked to a different account/)
    expect(accountErrorMessage('not_verified')).toMatch(/unverified/)
    expect(accountErrorMessage('session_changed')).toMatch(/session changed/i)
    expect(accountErrorMessage('not_a_member')).toMatch(/not a member/)
    expect(accountErrorMessage('last_method')).toMatch(/at least one sign-in method/)
    expect(accountErrorMessage('org_enforced')).toMatch(/requires this sign-in method/)
    expect(accountErrorMessage('scim_managed')).toMatch(/manages this sign-in method/)
    expect(accountErrorMessage('sso_config_not_found')).toMatch(/no longer configured/)
    expect(accountErrorMessage('unknown_provider')).toMatch(/not supported/)
  })

  test('falls back to a generic message that does not echo the raw code', () => {
    // Backend/IdP error strings must not be surfaced verbatim.
    expect(accountErrorMessage('mystery_code')).not.toContain('mystery_code')
    expect(accountErrorMessage('mystery_code')).toMatch(/something went wrong/i)
  })

  test('maps the SSO authorize error codes', () => {
    expect(accountErrorMessage('sso_discovery_failed')).toMatch(/could not reach/i)
    expect(accountErrorMessage('sso_misconfigured')).toMatch(/misconfigured/)
  })
})

describe('knownErrorMessage', () => {
  test('returns friendly copy for known codes', () => {
    expect(knownErrorMessage('authentication_failed')).toMatch(/authentication with the provider/i)
    expect(knownErrorMessage('sso_discovery_failed')).toMatch(/could not reach/i)
  })

  test('maps the email verification link codes', () => {
    expect(knownErrorMessage('verification_expired')).toMatch(/expired.*log in with your password/i)
    expect(knownErrorMessage('invalid_verification_token')).toMatch(/isn't valid/)
    expect(knownErrorMessage('password_auth_disabled')).toMatch(/disabled/)
  })

  test('returns null for unknown values so curated backend messages pass through', () => {
    expect(knownErrorMessage('You have a pending invite to this organisation.')).toBeNull()
    expect(knownErrorMessage('mystery_code')).toBeNull()
  })
})

describe('loginNotice', () => {
  test('returns copy for known notice codes', () => {
    expect(loginNotice('account_deleted')).toMatch(/account has been permanently deleted/i)
  })

  test('returns null for anything else, so links cannot inject text', () => {
    expect(loginNotice('Your password was reset')).toBeNull()
    expect(loginNotice('mystery_code')).toBeNull()
  })

  test('the account-deleted redirect carries a known notice', () => {
    const notice = new URL(ACCOUNT_DELETED_LOGIN_URL, 'https://localhost').searchParams.get(
      'notice'
    )
    expect(loginNotice(notice!)).not.toBeNull()
  })
})

describe('isReauthError', () => {
  test('detects the fresh-session gate error', () => {
    expect(isReauthError('reauth_required')).toBe(true)
    expect(isReauthError('GraphQL error: reauth_required')).toBe(true)
  })
  test('ignores unrelated messages and nullish input', () => {
    expect(isReauthError('some other error')).toBe(false)
    expect(isReauthError(undefined)).toBe(false)
    expect(isReauthError(null)).toBe(false)
  })
})

describe('buildReauthUrl', () => {
  test('encodes the return path into the login callbackUrl', () => {
    expect(buildReauthUrl('/account')).toBe('/login?callbackUrl=%2Faccount&reauth=1')
    expect(buildReauthUrl('/account?action=email&step=verify')).toBe(
      '/login?callbackUrl=%2Faccount%3Faction%3Demail%26step%3Dverify&reauth=1'
    )
  })

  test('REAUTH_URL keeps its historical shape', () => {
    expect(REAUTH_URL).toBe('/login?callbackUrl=%2Faccount&reauth=1')
  })
})

describe('reauthRedirectUrl', () => {
  afterEach(() => {
    window.history.replaceState(null, '', '/')
  })

  test('returns to the current path when no dialog state is registered', () => {
    window.history.replaceState(null, '', '/account')
    expect(reauthRedirectUrl()).toBe('/login?callbackUrl=%2Faccount&reauth=1')
  })

  test('drops stale search params from the current URL', () => {
    window.history.replaceState(null, '', '/account?linked=github')
    expect(reauthRedirectUrl()).toBe('/login?callbackUrl=%2Faccount&reauth=1')
  })

  test('carries the registered dialog state in the callbackUrl', () => {
    window.history.replaceState(null, '', '/account')
    const unregister = registerReauthState(() => ({
      action: 'email',
      step: 'verify',
      newEmail: 'new@example.com',
    }))
    expect(reauthRedirectUrl()).toBe(
      `/login?callbackUrl=${encodeURIComponent(
        '/account?action=email&step=verify&newEmail=new%40example.com'
      )}&reauth=1`
    )
    unregister()
    expect(reauthRedirectUrl()).toBe('/login?callbackUrl=%2Faccount&reauth=1')
  })

  test('unregister only clears its own getter', () => {
    window.history.replaceState(null, '', '/account')
    const unregisterOld = registerReauthState(() => ({ action: 'delete' }))
    const unregisterNew = registerReauthState(() => ({ action: 'unlink', identity: 'id-1' }))
    // An out-of-order cleanup from a closed dialog must not drop the newer one.
    unregisterOld()
    expect(reauthRedirectUrl()).toBe(
      `/login?callbackUrl=${encodeURIComponent('/account?action=unlink&identity=id-1')}&reauth=1`
    )
    unregisterNew()
  })

  test('ignores an empty state object', () => {
    window.history.replaceState(null, '', '/account')
    const unregister = registerReauthState(() => ({}))
    expect(reauthRedirectUrl()).toBe('/login?callbackUrl=%2Faccount&reauth=1')
    unregister()
  })
})

describe('requestReauthPrompt', () => {
  test('returns false when no prompt is mounted — caller hard-redirects', () => {
    expect(requestReauthPrompt('/login?callbackUrl=%2Faccount&reauth=1')).toBe(false)
  })

  test('delivers the login URL to the mounted prompt', () => {
    const seen: string[] = []
    const unregister = registerReauthPromptListener((url) => seen.push(url))
    expect(requestReauthPrompt('/login?callbackUrl=%2Faccount&reauth=1')).toBe(true)
    expect(seen).toEqual(['/login?callbackUrl=%2Faccount&reauth=1'])
    unregister()
    expect(requestReauthPrompt('/login?callbackUrl=%2Faccount&reauth=1')).toBe(false)
  })

  test('unregister only clears its own listener', () => {
    const unregisterOld = registerReauthPromptListener(() => {})
    const seen: string[] = []
    const unregisterNew = registerReauthPromptListener((url) => seen.push(url))
    unregisterOld()
    expect(requestReauthPrompt('/login?x=1')).toBe(true)
    expect(seen).toEqual(['/login?x=1'])
    unregisterNew()
  })
})
