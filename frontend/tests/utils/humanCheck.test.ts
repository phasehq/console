import {
  HUMAN_CHECK_ACTIONS,
  HumanCheckError,
  clearHumanCheckPassHint,
  hasPassHint,
  markHumanCheckPassed,
  humanCheckErrorCode,
  humanCheckField,
  isHumanCheckError,
  loadHumanCheckConfig,
  resetHumanCheckState,
} from '@/utils/humanCheck'
import { RevealError } from '@/utils/lockbox'

describe('humanCheckField', () => {
  it('adds the token only when there is one', () => {
    expect(humanCheckField('t')).toEqual({ humanCheckToken: 't' })
    expect(humanCheckField(undefined)).toEqual({})
    expect(humanCheckField('')).toEqual({})
  })
})

describe('humanCheckErrorCode', () => {
  it('reads REST, GraphQL and lockbox errors', () => {
    expect(humanCheckErrorCode({ response: { data: { code: 'human_check_required' } } })).toBe(
      'human_check_required'
    )
    expect(
      humanCheckErrorCode({ graphQLErrors: [{ extensions: { code: 'HUMAN_CHECK_FAILED' } }] })
    ).toBe('human_check_failed')
    expect(humanCheckErrorCode(new RevealError(403, 'human_check_failed'))).toBe(
      'human_check_failed'
    )
  })

  it('ignores other errors', () => {
    expect(humanCheckErrorCode({ response: { data: { code: 'csrf_failed' } } })).toBeNull()
    expect(humanCheckErrorCode(new RevealError(403))).toBeNull()
    expect(humanCheckErrorCode(new Error('x'))).toBeNull()
    expect(humanCheckErrorCode(null)).toBeNull()
  })

  it('counts failures of the widget itself', () => {
    expect(isHumanCheckError(new HumanCheckError('x'))).toBe(true)
  })
})

describe('loadHumanCheckConfig', () => {
  beforeEach(() => resetHumanCheckState())

  const respond = (body: unknown, ok = true) => {
    const fetchMock = jest.fn(() => Promise.resolve({ ok, json: () => Promise.resolve(body) }))
    ;(globalThis as any).fetch = fetchMock
    return fetchMock
  }

  it('fetches once and shares the answer', async () => {
    const fetchMock = respond({
      humanCheck: {
        enabled: true,
        provider: 'turnstile',
        siteKey: 'k',
        passedActions: ['login', 'not_an_action'],
      },
    })
    const [a, b] = await Promise.all([loadHumanCheckConfig(), loadHumanCheckConfig()])
    expect(a).toEqual({
      enabled: true,
      provider: 'turnstile',
      siteKey: 'k',
      passedActions: ['login'],
    })
    expect(b).toBe(a)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect((fetchMock.mock.calls[0] as any[])[1]).toMatchObject({ credentials: 'include' })
  })

  it('reads a missing or malformed pass list as no pass', async () => {
    respond({ humanCheck: { enabled: true, provider: 'turnstile', siteKey: 'k', passed: true } })
    expect(await loadHumanCheckConfig()).toMatchObject({ passedActions: [] })
  })

  it('treats anything unexpected as off', async () => {
    respond({ humanCheck: { enabled: true, provider: 'other', siteKey: 'k' } })
    expect(await loadHumanCheckConfig()).toEqual({ enabled: false })
    respond({}, false)
    expect(await loadHumanCheckConfig(true)).toEqual({ enabled: false })
  })
})

describe('pass hints', () => {
  beforeEach(() => resetHumanCheckState())

  it('are kept per group of actions', () => {
    markHumanCheckPassed(HUMAN_CHECK_ACTIONS.emailCheck)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.login)).toBe(true)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.createOrganisation)).toBe(true)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.lockboxOpen)).toBe(false)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.resendVerification)).toBe(false)

    markHumanCheckPassed(HUMAN_CHECK_ACTIONS.lockboxOpen)
    clearHumanCheckPassHint(HUMAN_CHECK_ACTIONS.login)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.emailCheck)).toBe(false)
    expect(hasPassHint(HUMAN_CHECK_ACTIONS.lockboxOpen)).toBe(true)
  })
})
