import {
  browserSupportsWebAuthn,
  sendSignal,
  startAuthentication,
  startRegistration,
  WebAuthnAbortService,
  WebAuthnError,
} from '@simplewebauthn/browser'
import { toast } from 'react-toastify'

// GraphQL JSONString fields arrive through Apollo as strings.
const parseOptions = (options: unknown) =>
  typeof options === 'string' ? JSON.parse(options) : options

export const passkeysSupported = () => browserSupportsWebAuthn()

// Firefox on Windows hands Windows an empty PRF input for `prf: {}`, which it rejects.
const withPrfInput = <T extends { extensions?: { prf?: { eval?: unknown } } }>(options: T): T => {
  const prf = options?.extensions?.prf
  if (!prf || prf.eval) return options
  return {
    ...options,
    extensions: {
      ...options.extensions,
      prf: { ...prf, eval: { first: crypto.getRandomValues(new Uint8Array(32)) } },
    },
  }
}

// The backend takes the browser's response as a JSON string.
export const createPasskey = async (options: unknown): Promise<string> => {
  const response = await startRegistration({ optionsJSON: withPrfInput(parseOptions(options)) })
  // Output for a throwaway input: the backend never needs PRF output.
  const prf = (response.clientExtensionResults as { prf?: { results?: unknown } } | undefined)?.prf
  if (prf) delete prf.results
  return JSON.stringify(response)
}

export const getPasskeyAssertion = async (options: unknown): Promise<string> =>
  JSON.stringify(await startAuthentication({ optionsJSON: parseOptions(options) }))

export const cancelPasskeyCeremony = () => WebAuthnAbortService.cancelCeremony()

// Resolves to null on cancel: some providers (Bitwarden) never settle once closed.
export const cancellable = <T>(ceremony: () => Promise<T>) => {
  let cancel = () => {}
  const result = new Promise<T | null>((resolve, reject) => {
    cancel = () => {
      resolve(null)
      cancelPasskeyCeremony()
    }
    ceremony().then(resolve, reject)
  })
  return { result, cancel: () => cancel() }
}

export const rpIdOf = (options: unknown): string | null => {
  const parsed = parseOptions(options) as { rp?: { id?: string }; rpId?: string } | null
  return parsed?.rp?.id ?? parsed?.rpId ?? null
}

export const credentialIdOf = (response: string): string | null => {
  try {
    return JSON.parse(response).id ?? null
  } catch {
    return null
  }
}

// The provider may delete the credential: only for ones the server doesn't hold.
export const forgetPasskey = async (rpId: string | null, credentialId: string | null) => {
  if (!rpId || !credentialId) return
  try {
    await sendSignal({ signalName: 'unknownCredential', rpID: rpId, credentialID: credentialId })
  } catch {
    // No Signal API support: nothing to do.
  }
}

export type PasskeyFailure = {
  // Dismissed or timed out: not an error as such.
  cancelled: boolean
  message: string
}

// Extensions (Bitwarden) relay this as a plain Error, so match the text too.
const DISMISSED = /timed out or was not allowed/i

const withDetail = (message: string, error: Error) =>
  error.message && error.message.length < 200 ? `${message} (${error.message})` : message

export const describePasskeyError = (error: unknown, fallback: string): PasskeyFailure => {
  if (!(error instanceof Error)) return { cancelled: false, message: fallback }
  const code = error instanceof WebAuthnError ? error.code : undefined
  const failure = (message: string) => ({ cancelled: false, message })

  if (!browserSupportsWebAuthn())
    return failure("This browser doesn't support passkeys. Use another method or browser.")
  // Browsers report cancel, timeout and "no passkey here" alike, by design.
  if (
    error.name === 'NotAllowedError' ||
    error.name === 'AbortError' ||
    code === 'ERROR_CEREMONY_ABORTED' ||
    DISMISSED.test(error.message)
  )
    return {
      cancelled: true,
      message:
        'The passkey request was cancelled or timed out. If your passkey is on another device or hardware security key, try again and choose it.',
    }
  if (code === 'ERROR_AUTHENTICATOR_PREVIOUSLY_REGISTERED' || error.name === 'InvalidStateError')
    return failure('This passkey or hardware security key is already registered to your account.')
  if (code === 'ERROR_INVALID_DOMAIN' || code === 'ERROR_INVALID_RP_ID')
    return failure(
      `Passkeys can't be used at ${window.location.hostname}. Open Phase Console at its usual address, or ask your administrator to check its passkey settings.`
    )
  if (error.name === 'SecurityError')
    return failure(
      withDetail(
        'Your browser blocked passkeys on this site. They need a secure connection with a trusted certificate.',
        error
      )
    )
  if (
    code === 'ERROR_AUTHENTICATOR_NO_SUPPORTED_PUBKEYCREDPARAMS_ALG' ||
    error.name === 'NotSupportedError'
  )
    return failure(
      "This passkey provider or hardware security key doesn't support the key types Phase Console accepts. Try another one."
    )
  if (code?.startsWith('ERROR_AUTHENTICATOR_MISSING') || error.name === 'ConstraintError')
    return failure(
      "This passkey provider or hardware security key can't meet the request's requirements. Try another one."
    )
  if (code === 'ERROR_AUTHENTICATOR_GENERAL_ERROR' || error.name === 'UnknownError')
    return failure(
      withDetail(
        'Your passkey provider or hardware security key reported an error. Try again, or use another one.',
        error
      )
    )
  return failure(withDetail(fallback, error))
}

export const notifyPasskeyFailure = (error: unknown, fallback: string) => {
  const failure = describePasskeyError(error, fallback)
  if (failure.cancelled) toast.info(failure.message, { autoClose: 6000 })
  else toast.error(failure.message, { autoClose: 8000 })
}
