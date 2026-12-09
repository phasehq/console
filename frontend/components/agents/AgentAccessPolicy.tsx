'use client'

import { FormEvent, useEffect, useId, useRef, useState } from 'react'
import { useMutation } from '@apollo/client'
import clsx from 'clsx'
import { FaCheck, FaEdit, FaLock, FaPlus, FaTrashAlt } from 'react-icons/fa'
import { toast } from 'react-toastify'
import GenericDialog from '@/components/common/GenericDialog'
import { Alert } from '@/components/common/Alert'
import { Button } from '@/components/common/Button'
import { Input } from '@/components/common/Input'
import { ChoiceGroup, MethodToggles } from '@/components/agents/AgentAccessControls'
import { SetAgentConnectionPolicyOp } from '@/graphql/mutations/agents/manageAgentAssets.gql'
import {
  CLASS_LABEL,
  EFFECTS,
  EFFECT_LABEL,
  OPERATION_CLASSES,
  POLICY_LIMITS,
  describeMatch,
  draftFromPolicy,
  newAdvancedRule,
  policyPayload,
  policyProblem,
  policyRestricts,
  readManagedPolicies,
  rowEffect,
  ruleRows,
  ruleTakesEffect,
  rulesInForce,
  rulesSaveTurnsOff,
  samePolicy,
  savedRuleCount,
  type AdvancedRuleDraft,
  type ManagedPolicy,
  type OperationClass,
  type PolicyDraft,
  type PolicyEffect,
  type RowChoice,
} from '@/utils/agents/accessPolicy'
import { APP_CLASS_HINT, isAppConnection, listWords, policySummary } from '@/utils/agents/appAccess'
import { ownValue } from '@/utils/agents/ownValue'

/** `app`: an app Connection, whose four classes are the secrets API's and which takes no HTTP rules. */
export type PolicyVariant = 'http' | 'app'

const EFFECT_STYLE: Record<PolicyEffect, string> = {
  allow: 'bg-emerald-600 text-white dark:bg-emerald-400/20 dark:text-emerald-300',
  ask: 'bg-amber-600 text-white dark:bg-amber-400/20 dark:text-amber-300',
  block: 'bg-red-600 text-white dark:bg-red-400/20 dark:text-red-300',
}

// A row on Default shows the Default's effect in its colour, lighter than an effect of its own.
const FOLLOWING_STYLE: Record<PolicyEffect, string> = {
  allow: 'bg-emerald-500/15 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-400',
  ask: 'bg-amber-500/15 text-amber-800 dark:bg-amber-400/10 dark:text-amber-400',
  block: 'bg-red-500/15 text-red-800 dark:bg-red-400/10 dark:text-red-400',
}

const EFFECT_OPTIONS = EFFECTS.map((effect) => ({
  value: effect,
  label: EFFECT_LABEL[effect],
  selectedClass: EFFECT_STYLE[effect],
}))

/**
 * An HTTP rule's effects: Ask and Block, since the stricter of rule and row wins and Allow
 * would change nothing. A stored Allow rule still shows it. A rule that changes nothing
 * does not show its effect in colour.
 */
const ruleOptions = (rule: AdvancedRuleDraft, inert: boolean) =>
  EFFECT_OPTIONS.filter((option) => option.value !== 'allow' || rule.effect === 'allow').map(
    (option) =>
      inert
        ? { ...option, selectedClass: 'bg-neutral-500/20 text-neutral-700 dark:text-neutral-300' }
        : option
  )

/** A row's choices: Default, with the effect it gives the row now, then an effect of its own. */
const rowOptions = (fallback: PolicyEffect) => [
  {
    value: 'default' as RowChoice,
    label: `Default · ${EFFECT_LABEL[fallback]}`,
    selectedClass: FOLLOWING_STYLE[fallback],
  },
  ...EFFECT_OPTIONS,
]

const EFFECT_TEXT: Record<PolicyEffect, string> = {
  allow: 'text-emerald-700 dark:text-emerald-400',
  ask: 'text-amber-700 dark:text-amber-400',
  block: 'text-red-700 dark:text-red-400',
}

/**
 * What the rows mean on AWS, where the method says little about what a call does. Shown
 * wherever an AWS Connection's rules are read or changed.
 */
export const AWS_CLASS_NOTE =
  'AWS sends most calls as POST, deletes included, so Create decides them. Delete covers only calls sent as DELETE, as S3 sends them, and a call that names an AWS action is a Create even when it is sent as a GET. To hold an Agent to reading, give this Connection a read-only IAM credential.'

const isAwsConnection = (serviceType: string) => serviceType.toLowerCase() === 'aws'

/** What a row covers: HTTP methods, or on an app Connection what it does with secrets. */
const rowHint = (name: OperationClass, app: boolean) =>
  app ? APP_CLASS_HINT[name] : CLASS_LABEL[name].hint

/** Why an HTTP rule changes nothing, or '' when it can change an answer. */
const noEffectLine = (draft: PolicyDraft, rule: AdvancedRuleDraft): string => {
  if (ruleTakesEffect(draft, rule)) return ''
  if (rule.effect === 'allow')
    return 'No effect: a rule can only make calls stricter. Choose Ask or Block, or remove it.'
  const rows = ruleRows(rule)
  const effects = EFFECTS.filter((effect) => rows.some((name) => rowEffect(draft, name) === effect))
  return `No effect: ${listWords(rows.map((name) => CLASS_LABEL[name].name))} ${
    rows.length === 1 ? 'is' : 'are'
  } already ${effects.map((effect) => EFFECT_LABEL[effect]).join(' or ')}.`
}

const MANAGED_NAME: Record<string, string> = { secret_guard: 'Secret guard' }

/** A policy Phase applies, by its name. */
export const managedPolicyName = (entry: ManagedPolicy) =>
  ownValue(MANAGED_NAME, entry.id) ??
  entry.id.replace(/_/g, ' ').replace(/^./, (letter) => letter.toUpperCase())

const ALWAYS_ON = 'Always on and cannot be turned off.'

// Said only when the server lists that rule for this Connection: not every provider has one.
const managedLine = (entry: ManagedPolicy) =>
  entry.rules.some((rule) => rule.class === 'credential_minting' && rule.effect === 'block')
    ? 'Blocks the calls Phase knows create a new credential on this service, such as new API tokens or keys. The Agent can still do anything else this credential allows, so give this Connection the narrowest credential. Always on and cannot be turned off.'
    : ALWAYS_ON

/**
 * Rules Phase applies to every Connection of a kind. They are listed, never
 * edited: the secret guard is always on.
 */
export function ManagedPolicies({ entries }: { entries: unknown }) {
  const managed = readManagedPolicies(entries)
  if (managed.length === 0) return null
  return (
    <section aria-label="Managed by Phase" className="space-y-1.5">
      <h4 className="text-2xs font-semibold uppercase tracking-wider text-neutral-500">
        Managed by Phase
      </h4>
      <ul className="space-y-1.5">
        {managed.map((entry) => (
          <li
            key={entry.id}
            data-managed-policy={entry.id}
            className="flex items-start gap-2.5 rounded-lg border border-neutral-500/20 bg-neutral-500/5 px-3 py-2"
          >
            {/* As tall as the title's line, so the lock sits level with the title. */}
            <span className="flex h-6 shrink-0 items-center">
              <FaLock aria-hidden="true" className="size-3 text-neutral-500" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-xs font-medium">{managedPolicyName(entry)}</p>
              <p className="text-xs font-normal text-neutral-500">{managedLine(entry)}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

/**
 * The rules of one Connection: a Default, a row per class of call that follows it until set,
 * and rules by method and path.
 */
export function PolicyEditor({
  draft,
  onChange,
  variant = 'http',
  stored,
}: {
  draft: PolicyDraft
  onChange: (draft: PolicyDraft) => void
  variant?: PolicyVariant
  /** The policy as saved, to tell which rules are in force now. */
  stored?: unknown
}) {
  const app = variant === 'app'
  const id = useId()
  const problem = policyProblem(draft)
  const turnedOff = stored === undefined ? new Set<string>() : rulesSaveTurnsOff(stored, draft)
  const setRule = (rule: AdvancedRuleDraft, patch: Partial<AdvancedRuleDraft>) =>
    onChange({
      ...draft,
      advanced: draft.advanced.map((candidate) =>
        candidate.id === rule.id ? { ...candidate, ...patch } : candidate
      ),
    })
  return (
    <div className="space-y-5">
      <section aria-label="Access rules" className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-3">
          <div className="min-w-0">
            <p className="text-xs font-medium">Default</p>
            <p className="text-2xs text-neutral-500">Rows set to Default follow this.</p>
          </div>
          <ChoiceGroup
            label="Default"
            value={draft.default}
            options={EFFECT_OPTIONS}
            onChange={(effect) => onChange({ ...draft, default: effect })}
          />
        </div>
        <ul className="divide-y divide-neutral-500/10 rounded-lg border border-neutral-500/20">
          {OPERATION_CLASSES.map((name) => (
            <li
              key={name}
              className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-3 py-2"
            >
              <div className="min-w-0">
                <p className="text-xs font-medium">{CLASS_LABEL[name].name}</p>
                <p className="text-2xs text-neutral-500">{rowHint(name, app)}</p>
              </div>
              <ChoiceGroup<RowChoice>
                label={`${CLASS_LABEL[name].name} calls`}
                value={draft.classes[name]}
                options={rowOptions(draft.default)}
                onChange={(choice) =>
                  onChange({ ...draft, classes: { ...draft.classes, [name]: choice } })
                }
              />
            </li>
          ))}
        </ul>
        <p className="text-xs text-neutral-500">
          Ask refuses the call and lets the Agent file a Change Request for it. Block refuses it
          outright.
        </p>
      </section>

      {!app && (
        <section aria-label="HTTP rules" className="space-y-3">
          <div className="space-y-1">
            <h4 className="text-2xs font-semibold uppercase tracking-wider text-neutral-500">
              HTTP rules
            </h4>
            <p className="text-xs text-neutral-500">
              A call that matches a rule gets the stricter of the rule and its row.
            </p>
          </div>
          {draft.advanced.map((rule, index) => {
            // A rule the stored policy gives effect to is shown as in force, with what saving does.
            const inForce = turnedOff.has(rule.id)
            const inert = inForce ? '' : noEffectLine(draft, rule)
            const note = inForce
              ? 'In force now, but saving the rules turns it off: a rule can only make calls stricter.'
              : inert
            return (
              <div
                key={rule.id}
                className="space-y-2 rounded-lg border border-neutral-500/20 bg-neutral-500/5 p-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <MethodToggles
                    label={`Methods for rule ${index + 1}`}
                    methods={rule.methods}
                    onChange={(methods) => setRule(rule, { methods })}
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    icon={FaTrashAlt}
                    title={`Remove rule ${index + 1}`}
                    aria-label={`Remove rule ${index + 1}`}
                    onClick={() =>
                      onChange({
                        ...draft,
                        advanced: draft.advanced.filter((candidate) => candidate.id !== rule.id),
                      })
                    }
                  />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="min-w-48 flex-1">
                    <Input
                      id={`${id}-path-${rule.id}`}
                      aria-label={`Path for rule ${index + 1}`}
                      value={rule.path}
                      setValue={(path) => setRule(rule, { path })}
                      placeholder="/v1/items/*"
                      maxLength={POLICY_LIMITS.path}
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </div>
                  <ChoiceGroup
                    label={`Effect for rule ${index + 1}`}
                    value={rule.effect}
                    options={ruleOptions(rule, !!inert)}
                    onChange={(effect) => setRule(rule, { effect })}
                  />
                </div>
                {note && <p className="text-2xs text-neutral-500">{note}</p>}
              </div>
            )
          })}
          <Button
            type="button"
            variant="secondary"
            icon={FaPlus}
            disabled={savedRuleCount(draft) >= POLICY_LIMITS.rules}
            onClick={() => onChange({ ...draft, advanced: [...draft.advanced, newAdvancedRule()] })}
          >
            Add HTTP rule
          </Button>
        </section>
      )}

      {problem && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {problem}
        </p>
      )}
    </div>
  )
}

/** The Connection's own rules, read-only and compact: the Default, each row, then each HTTP rule. */
export function PolicyReadOnly({
  policy,
  variant = 'http',
}: {
  policy: unknown
  variant?: PolicyVariant
}) {
  const draft = draftFromPolicy(policy)
  // As the proxy reads the stored rules, which a policy written elsewhere may not match.
  const inForce = rulesInForce(policy)
  const app = variant === 'app'
  return (
    <ul aria-label="Access rules in force" className="space-y-1 text-xs font-medium">
      <li className="flex items-center justify-between gap-3">
        <span>Default</span>
        <span className={EFFECT_TEXT[draft.default]}>{EFFECT_LABEL[draft.default]}</span>
      </li>
      {OPERATION_CLASSES.map((name) => {
        const effect = rowEffect(draft, name)
        return (
          <li key={name} className="flex items-center justify-between gap-3">
            <span className="min-w-0">
              {CLASS_LABEL[name].name}{' '}
              <span className="font-normal text-neutral-500">{rowHint(name, app)}</span>
            </span>
            <span className={clsx('shrink-0', EFFECT_TEXT[effect])}>
              {draft.classes[name] === 'default'
                ? `Default · ${EFFECT_LABEL[effect]}`
                : EFFECT_LABEL[effect]}
            </span>
          </li>
        )
      })}
      {(app ? [] : draft.advanced).map((rule, index) => {
        const inert = !inForce[index]
        return (
          <li key={rule.id} className="flex items-center justify-between gap-3">
            <code className="min-w-0 break-all font-normal">
              {describeMatch({
                methods: rule.methods.length > 0 ? rule.methods : undefined,
                path: rule.path || undefined,
              })}
            </code>
            <span
              className={clsx(
                'shrink-0',
                inert ? 'font-normal text-neutral-500' : EFFECT_TEXT[rule.effect]
              )}
            >
              {EFFECT_LABEL[rule.effect]}
              {inert && ' · No effect'}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

export type PolicyConnection = {
  id: string
  name: string
  serviceType: string
  policy?: unknown
}

/** "Edit" on a Connection's access rules: opens the editor and saves it. */
export function EditConnectionPolicyDialog({ connection }: { connection: PolicyConnection }) {
  const dialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const initial = useRef<PolicyDraft>(draftFromPolicy(connection.policy))
  const opened = useRef<unknown>(connection.policy)
  const [draft, setDraft] = useState<PolicyDraft>(initial.current)
  const [failure, setFailure] = useState('')
  const [refused, setRefused] = useState(false)
  const [save, { loading, client }] = useMutation(SetAgentConnectionPolicyOp)
  const problem = policyProblem(draft)
  const changed = !samePolicy(draft, initial.current)
  const variant: PolicyVariant = isAppConnection(connection.serviceType) ? 'app' : 'http'

  const begin = () => {
    opened.current = connection.policy
    initial.current = draftFromPolicy(connection.policy)
    setDraft(initial.current)
    setFailure('')
    setRefused(false)
  }

  // After a refused save, rules fetched again that differ from the ones opened replace the draft.
  useEffect(() => {
    if (!refused || JSON.stringify(connection.policy) === JSON.stringify(opened.current)) return
    opened.current = connection.policy
    initial.current = draftFromPolicy(connection.policy)
    setDraft(initial.current)
    setRefused(false)
  }, [refused, connection.policy])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setFailure('')
    if (problem || !changed) return
    try {
      await save({
        variables: {
          connectionId: connection.id,
          // Null clears the rules: a policy that allows everything is stored as none.
          policy: policyPayload(draft),
          // Refused, rather than saved over, once the stored rules are no longer these.
          expectedPolicy: opened.current ?? null,
        },
        refetchQueries: ['GetAgentAssets', 'GetAgentDetail'],
        awaitRefetchQueries: true,
      })
      toast.success('Access rules saved')
      dialogRef.current?.closeModal()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : 'Could not save the access rules')
      setRefused(true)
      client
        .refetchQueries({ include: ['GetAgentAssets', 'GetAgentDetail'] })
        .catch(() => undefined)
    }
  }

  return (
    <GenericDialog
      ref={dialogRef}
      title={`Access rules for ${connection.name}`}
      size="md"
      buttonVariant="ghost"
      buttonContent="Edit"
      buttonProps={{ icon: FaEdit, title: 'Edit access rules' }}
      onOpen={begin}
    >
      <form onSubmit={submit} className="space-y-4 pt-4">
        <p className="text-xs text-neutral-500">
          These rules apply to every Workflow granted <strong>{connection.name}</strong>. They can
          narrow what the Connection allows, never widen it.
        </p>
        {isAwsConnection(connection.serviceType) && (
          <p className="text-xs text-neutral-500">{AWS_CLASS_NOTE}</p>
        )}
        <PolicyEditor draft={draft} onChange={setDraft} variant={variant} stored={opened.current} />
        {failure && (
          <div role="alert">
            <Alert variant="danger" icon size="sm">
              <span className="text-xs">{failure}</span>
            </Alert>
          </div>
        )}
        <div className="flex justify-end">
          <Button
            type="submit"
            icon={FaCheck}
            isLoading={loading}
            disabled={!changed || !!problem}
            title={problem || (changed ? undefined : 'Nothing has changed.')}
          >
            Save rules
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}

/**
 * A Connection's policies in a few words, for its row: its own rules, then the ones Phase
 * applies. A Connection that takes no rules has none to show.
 */
export function ConnectionPoliciesSummary({
  connection,
}: {
  connection: PolicyConnection & { takesPolicy?: boolean; managedPolicies?: unknown }
}) {
  if (!connection.takesPolicy)
    return (
      <span className="text-xs text-neutral-500" title="This Connection takes no access rules">
        None
      </span>
    )
  const restricts = policyRestricts(connection.policy)
  // The Console enforces an app Connection's rules itself: Phase manages none there.
  const managed = isAppConnection(connection.serviceType)
    ? []
    : readManagedPolicies(connection.managedPolicies)
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
      <span
        title={
          restricts
            ? 'Access rules restrict what Workflows can do with this Connection'
            : 'Access rules let Workflows make every call through this Connection'
        }
        className={clsx(
          'font-medium',
          restricts ? 'text-amber-700 dark:text-amber-400' : 'text-zinc-700 dark:text-zinc-300'
        )}
      >
        {policySummary(connection.policy)}
      </span>
      {managed.map((entry) => (
        <span
          key={entry.id}
          title="Managed by Phase: always on"
          className="inline-flex items-center gap-1 whitespace-nowrap text-neutral-500"
        >
          <FaLock aria-hidden="true" className="size-2.5 shrink-0" />
          {managedPolicyName(entry)}
        </span>
      ))}
    </span>
  )
}

/**
 * What a Connection's details show for access: the member's own rules, which they can edit,
 * then what Phase always applies. Connections that take no rules show neither.
 */
export function ConnectionPolicyBlocks({
  connection,
  canEdit,
}: {
  connection: PolicyConnection & { takesPolicy?: boolean; managedPolicies?: unknown }
  canEdit: boolean
}) {
  if (!connection.takesPolicy) return null
  // The Console enforces an app Connection's rules itself: Phase manages none there.
  const app = isAppConnection(connection.serviceType)
  return (
    <div className="space-y-4">
      <section aria-label="Editable policies" className="space-y-1.5">
        <div className="flex items-center justify-between gap-3">
          <h4 className="text-2xs font-semibold uppercase tracking-wider text-neutral-500">
            Editable policies
          </h4>
          {canEdit && <EditConnectionPolicyDialog connection={connection} />}
        </div>
        <PolicyReadOnly policy={connection.policy} variant={app ? 'app' : 'http'} />
        {isAwsConnection(connection.serviceType) && policyRestricts(connection.policy) && (
          <p className="text-xs text-neutral-500">{AWS_CLASS_NOTE}</p>
        )}
      </section>
      {!app && <ManagedPolicies entries={connection.managedPolicies} />}
    </div>
  )
}
