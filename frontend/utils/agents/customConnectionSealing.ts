/**
 * Seals a custom Connection's secret in the browser, bound to its hosts. Nothing here
 * keeps a secret: callers pass values in and get ciphertext back.
 */

import { encryptAsymmetric, randomFormattedKeyPair } from '@/utils/crypto/general'
import {
  agentVisibleTexts,
  boundHosts,
  secretFieldNames,
  secretValueProblem,
  type HttpDefinition,
} from '@/utils/agents/httpDefinition'
import { ownValue } from '@/utils/agents/ownValue'

export const SEALED_VALUE_VERSION = 1

/**
 * The exact plaintext that gets sealed: `{"v":1,"hosts":[…],"fields":{…}}`.
 * `hosts` binds host and port only. The proxy decodes it strictly.
 */
export const sealedValuePlaintext = (
  definition: Pick<HttpDefinition, 'hosts' | 'fields'>,
  secrets: Record<string, string>
): string => {
  const names = secretFieldNames(definition)
  const unknown = Object.keys(secrets).filter((name) => !names.includes(name))
  if (unknown.length > 0) throw new Error('A secret was entered for a field that does not exist.')
  // A field may be named after something every object has, such as `constructor`.
  const fields = Object.fromEntries(
    names.map((name) => {
      const value = ownValue(secrets, name)
      if (typeof value !== 'string' || value === '')
        throw new Error(`Enter the secret for ${name}.`)
      return [name, value]
    })
  )
  return JSON.stringify({
    v: SEALED_VALUE_VERSION,
    hosts: boundHosts(definition.hosts).map((rule) =>
      rule.port === undefined
        ? { match: rule.match, value: rule.value }
        : { match: rule.match, value: rule.value, port: rule.port }
    ),
    fields,
  })
}

/** The first reason any entered secret would be refused, or ''. */
export const secretsProblem = (
  definition: HttpDefinition,
  secrets: Record<string, string>
): string => {
  for (const name of secretFieldNames(definition)) {
    const value = ownValue(secrets, name)
    if (typeof value !== 'string' || value === '') return `Enter the secret for ${name}.`
    const problem = secretValueProblem(value, definition)
    if (problem) return problem
  }
  return ''
}

/** Seal new secret values to an existing Connection's public key. */
export const sealCustomConnectionValue = async (
  definition: HttpDefinition,
  secrets: Record<string, string>,
  encryptionPublicKey: string
): Promise<string> => {
  if (!/^[0-9a-f]{64}$/.test(encryptionPublicKey))
    throw new Error('This Connection has no encryption key. Reload and try again.')
  return encryptAsymmetric(sealedValuePlaintext(definition, secrets), encryptionPublicKey)
}

export type NewConnectionMaterial = {
  encryptionPublicKey: string
  sealedValue: string
  serverWrappedKey: string
}

/**
 * Everything a new custom Connection needs: a fresh keypair, the value sealed
 * to it, and the private key wrapped to the server.
 */
export const newCustomConnectionMaterial = async (
  definition: HttpDefinition,
  secrets: Record<string, string>,
  serverPublicKey: string
): Promise<NewConnectionMaterial> => {
  if (!serverPublicKey) throw new Error('The server key is not available yet. Try again.')
  const plaintext = sealedValuePlaintext(definition, secrets)
  const keyPair = await randomFormattedKeyPair('hex')
  return {
    encryptionPublicKey: keyPair.publicKey,
    sealedValue: await encryptAsymmetric(plaintext, keyPair.publicKey),
    serverWrappedKey: await encryptAsymmetric(keyPair.privateKey, serverPublicKey),
  }
}

export type SecretRequirement = {
  required: boolean
  hostsChanged: boolean
  fieldsChanged: boolean
  /** Plain HTTP was turned on: the stored value may now travel unencrypted. */
  plainHttpEnabled: boolean
  /** A secret is sent somewhere the stored definition does not send it. */
  placementChanged: boolean
  /** The Agent can read text the stored definition does not have. */
  textAdded: boolean
  /** A host rule, path included, that the stored definition does not have. */
  hostRulesWidened: boolean
  /** Why the secret is asked for again; '' when it is not, or on a first entry. */
  reason: string
}

type RequirementShape = Pick<HttpDefinition, 'hosts' | 'fields' | 'allowPlainHttp'> &
  Partial<Pick<HttpDefinition, 'injections'>>

const PLAIN_HTTP_REASON =
  'Plain HTTP was turned on, so the secret may now be sent unencrypted. Enter the secret again to confirm it.'

const TEXT_REASON =
  'Text the Agent can read changed, such as an identifier, a prefix, a header name or a path. Enter the secret again so it can be checked against that text.'

const PLACEMENT_REASON =
  'Where a secret is sent changed, such as from a header to a query parameter. A secret in a URL can come back to the Agent in a redirect or an error, so enter the secret again to confirm it.'

const HOST_RULES_REASON =
  'A host rule now covers paths it did not. Enter the secret again to confirm it may be sent there.'

/** A host rule, path included, the stored one lacks. Mirrors `widens_host_rules`. */
const widensHostRules = (current: RequirementShape, requested: RequirementShape) => {
  const rules = (shape: RequirementShape) =>
    shape.hosts.map((rule) =>
      JSON.stringify([
        String(rule.value).toLowerCase().replace(/\.+$/, ''),
        rule.match,
        rule.port ?? null,
        rule.path ?? null,
      ])
    )
  const known = new Set(rules(current))
  return rules(requested).some((rule) => !known.has(rule))
}

/**
 * Whether a definition sends a secret in a place the stored one does not: another header, a
 * query parameter, or basic authentication. Mirrors `sends_secret_somewhere_new` on the backend.
 */
const sendsSecretSomewhereNew = (current: RequirementShape, requested: RequirementShape) => {
  const places = (shape: RequirementShape) =>
    new Set(
      (shape.injections ?? []).map((injection) =>
        JSON.stringify([
          injection.type,
          'name' in injection && typeof injection.name === 'string'
            ? injection.type === 'header'
              ? injection.name.toLowerCase()
              : injection.name
            : '',
          injection.field,
        ])
      )
    )
  const known = places(current)
  return Array.from(places(requested)).some((place) => !known.has(place))
}

/**
 * Whether a definition shows the Agent text the stored one does not: the stored secret was
 * only checked against the stored text. Mirrors `adds_agent_visible_text` on the backend.
 */
const addsAgentVisibleText = (current: RequirementShape, requested: RequirementShape) => {
  const texts = (shape: RequirementShape) =>
    agentVisibleTexts({ ...shape, injections: shape.injections ?? [] }).map(({ text }) => text)
  const known = new Set(texts(current))
  return texts(requested).some((text) => !known.has(text))
}

/**
 * Whether a definition change needs the secret entered again: when the bound hosts or the
 * secret field set change, plain HTTP is turned on, a secret is sent somewhere new, the
 * Agent can read new text, or a host rule reaches paths it did not.
 */
export const secretRequirement = (
  current: RequirementShape | null | undefined,
  requested: RequirementShape | null | undefined
): SecretRequirement => {
  const none = {
    required: false,
    hostsChanged: false,
    fieldsChanged: false,
    plainHttpEnabled: false,
    placementChanged: false,
    textAdded: false,
    hostRulesWidened: false,
    reason: '',
  }
  if (!requested) return none
  if (!current) return { ...none, required: true }
  const hostsChanged =
    JSON.stringify(boundHosts(current.hosts)) !== JSON.stringify(boundHosts(requested.hosts))
  const before = secretFieldNames(current).sort()
  const after = secretFieldNames(requested).sort()
  const fieldsChanged = JSON.stringify(before) !== JSON.stringify(after)
  const plainHttpEnabled = requested.allowPlainHttp === true && current.allowPlainHttp !== true
  const placementChanged = sendsSecretSomewhereNew(current, requested)
  const textAdded = addsAgentVisibleText(current, requested)
  const hostRulesWidened = widensHostRules(current, requested)
  const rebound = hostsChanged
    ? fieldsChanged
      ? 'The allowed hosts and the set of secrets changed. The stored value is sealed to its hosts and holds exactly its secrets, so enter every secret again.'
      : 'The allowed hosts changed. The stored value is sealed to the hosts it may be sent to, so enter the secret again.'
    : fieldsChanged
      ? 'The set of secrets changed. The stored value holds exactly its secrets, so enter every secret again.'
      : ''
  const reason = [
    rebound,
    plainHttpEnabled ? PLAIN_HTTP_REASON : '',
    placementChanged && !fieldsChanged ? PLACEMENT_REASON : '',
    // A new host is new text too, and so is a new header or parameter name; their own
    // reasons already ask for the secret.
    textAdded && !rebound && !placementChanged ? TEXT_REASON : '',
    hostRulesWidened && !rebound && !placementChanged && !textAdded ? HOST_RULES_REASON : '',
  ]
    .filter(Boolean)
    .join(' ')
  return {
    required:
      hostsChanged ||
      fieldsChanged ||
      plainHttpEnabled ||
      placementChanged ||
      textAdded ||
      hostRulesWidened,
    hostsChanged,
    fieldsChanged,
    plainHttpEnabled,
    placementChanged,
    textAdded,
    hostRulesWidened,
    reason,
  }
}
