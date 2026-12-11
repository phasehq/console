'use client'

import { FormEvent, useContext, useEffect, useRef, useState } from 'react'
import { useApolloClient, useMutation, useQuery } from '@apollo/client'
import { RadioGroup } from '@headlessui/react'
import {
  FaArrowRight,
  FaCheck,
  FaChevronDown,
  FaChevronRight,
  FaCheckCircle,
  FaCircle,
  FaEdit,
  FaKey,
  FaPlus,
  FaTimes,
  FaTrashAlt,
  FaUnlink,
} from 'react-icons/fa'
import { toast } from 'react-toastify'
import GenericDialog from '@/components/common/GenericDialog'
import { Button, ButtonProps, ButtonVariant } from '@/components/common/Button'
import { Input } from '@/components/common/Input'
import { Textarea } from '@/components/common/TextArea'
import CopyButton from '@/components/common/CopyButton'
import { agentHarnessMeta, agentServiceMeta } from '@/components/agents/AgentBrandIcons'
import { AgentHarnessPicker } from '@/components/agents/AgentHarnessPicker'
import { AgentSelect } from '@/components/agents/AgentSelect'
import { AccessEndsField } from '@/components/agents/AgentAccessControls'
import {
  UNTIL_REVOKED,
  accessEndsGrantArgs,
  accessEndsValue,
  type AccessEnds,
} from '@/utils/agents/accessDuration'
import { generateAgentName } from '@/utils/agents/names'
import { isAppConnection, TOKEN_HOLDERS_LINE } from '@/utils/agents/appAccess'
import { ownValue } from '@/utils/agents/ownValue'
import { getHostname } from '@/utils/appConfig'
import { toastUnhandledError } from '@/utils/errors'
import { organisationContext } from '@/contexts/organisationContext'
import { ApiOrganisationPlanChoices } from '@/apollo/graphql'
import { UpsellDialog } from '@/components/settings/organisation/UpsellDialog'
import { PlanLabel } from '@/components/settings/organisation/PlanLabel'
import { GetOrganisationPlan } from '@/graphql/queries/organisation/getOrganisationPlan.gql'
import {
  CreateAgentOp,
  CreateAgentWorkflowOp,
  DeleteAgentOp,
  GrantAgentWorkflowOp,
  MintAgentTokenOp,
  UpdateAgentOp,
  UpdateAgentWorkflowOp,
} from '@/graphql/mutations/agents/manageAgents.gql'

type DialogHandle = { closeModal: () => void; openModal: () => void }
type NamedItem = { id: string; name: string }
const TOKEN_EXPIRY_PRESETS: Array<{ value: string; label: string; seconds?: number }> = [
  { value: 'none', label: 'No expiry' },
  { value: '24h', label: '24 hours', seconds: 86400 },
  { value: '7d', label: '7 days', seconds: 604800 },
  { value: '30d', label: '30 days', seconds: 2592000 },
  { value: 'custom', label: 'Custom' },
]

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : 'The operation could not be completed'

const showError = (error: unknown) =>
  toastUnhandledError(error, 'The operation could not be completed')

const AUTH_COMMAND = 'phase auth --mode token'

// The copied command names this instance, so the CLI skips asking for it.
const authCommandForThisInstance = () => {
  const host = getHostname()
  return host ? `PHASE_HOST=${host} ${AUTH_COMMAND}` : AUTH_COMMAND
}

const CLI_HARNESS_FLAGS: Record<string, string> = {
  claude_code: 'claude-code',
  codex: 'codex',
  cursor: 'cursor',
  opencode: 'opencode',
  copilot: 'copilot',
}

const aiEnableCommand = (harnessType?: string) => {
  const harness = harnessType ? ownValue(CLI_HARNESS_FLAGS, harnessType.toLowerCase()) : undefined
  return harness ? `phase ai enable --harness ${harness}` : 'phase ai enable'
}

function FieldLabel({ children, required }: { children: React.ReactNode; required?: boolean }) {
  return (
    <label className="block text-xs text-neutral-500 mb-2">
      {children}
      {required && <span className="ml-1 text-red-500">*</span>}
    </label>
  )
}

/**
 * One-time token reveal panel shared by the Agent creation and token minting
 * flows: a manual authentication sequence, safety notice, and copy actions.
 */
function AgentTokenReveal({
  token,
  harnessType,
  footer,
  onCopied,
}: {
  token: string
  harnessType?: string
  footer?: React.ReactNode
  /** Called when the token is copied, with the button or by selecting it. */
  onCopied?: () => void
}) {
  const enableCommand = aiEnableCommand(harnessType)
  const harness = harnessType ? agentHarnessMeta(harnessType) : null

  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-neutral-500/20 bg-neutral-500/5 p-3">
        <h4 className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">Initial setup</h4>
        <ol className="mt-3 space-y-3 text-xs text-neutral-600 dark:text-neutral-400">
          <li className="flex gap-2.5">
            <span className="font-semibold text-emerald-600 dark:text-emerald-400">1.</span>
            <span>Open a terminal on the machine where your Agent harness runs.</span>
          </li>
          <li className="flex gap-2.5">
            <span className="font-semibold text-emerald-600 dark:text-emerald-400">2.</span>
            <div className="min-w-0 flex-1">
              <span>Run this command:</span>
              <div className="mt-2 flex min-w-0 items-center justify-between gap-3 rounded-lg bg-zinc-950 px-3 py-2 text-zinc-100">
                <code className="min-w-0 overflow-x-auto font-mono text-xs">{AUTH_COMMAND}</code>
                <CopyButton
                  value={authCommandForThisInstance()}
                  buttonVariant="secondary"
                  title="Copy authentication command"
                />
              </div>
            </div>
          </li>
          <li className="flex gap-2.5">
            <span className="font-semibold text-emerald-600 dark:text-emerald-400">3.</span>
            <div className="min-w-0 flex-1">
              <span>
                Paste this token only into the Phase CLI prompt. Don&apos;t paste it into your AI
                chat.
              </span>
              <div className="mt-2 overflow-hidden rounded-xl border border-emerald-500/30 shadow-sm">
                <div className="flex items-center justify-between gap-3 border-b border-emerald-500/20 bg-emerald-500/10 px-3 py-2">
                  <span className="flex items-center gap-2 text-xs font-semibold text-emerald-800 dark:text-emerald-300">
                    <FaKey aria-hidden="true" /> Agent token
                  </span>
                  <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-2xs font-medium text-amber-700 dark:text-amber-400">
                    Don&apos;t share with AI
                  </span>
                </div>
                <div className="ph-no-capture flex items-start gap-3 bg-white px-3 py-3 dark:bg-zinc-900">
                  <code
                    className="min-w-0 flex-1 select-all break-all font-mono text-xs leading-5 text-zinc-800 dark:text-zinc-200"
                    onCopy={onCopied}
                  >
                    {token}
                  </code>
                  <CopyButton
                    value={token}
                    buttonVariant="primary"
                    title="Copy Agent token"
                    onCopy={onCopied}
                  />
                </div>
              </div>
              <p className="mt-2 text-2xs text-amber-700 dark:text-amber-400">
                This token is shown only once. Copy it before you close this dialog.
              </p>
            </div>
          </li>
          <li className="flex gap-2.5">
            <span className="font-semibold text-emerald-600 dark:text-emerald-400">4.</span>
            <div className="min-w-0 flex-1">
              <span>
                {harness && harness.value !== 'other'
                  ? `Install the Phase skill for ${harness.label}:`
                  : 'Select your Agent harness and install the Phase skill:'}
              </span>
              <div className="mt-2 flex min-w-0 items-center justify-between gap-3 rounded-lg bg-zinc-950 px-3 py-2 text-zinc-100">
                <code className="min-w-0 overflow-x-auto font-mono text-xs">{enableCommand}</code>
                <CopyButton
                  value={enableCommand}
                  buttonVariant="secondary"
                  title="Copy AI enable command"
                />
              </div>
            </div>
          </li>
        </ol>
      </div>
      {footer}
    </div>
  )
}

/** Upgrade prompt shown in place of a create button once the plan's limit is reached. */
function PlanLimitUpsell({
  plan,
  label,
  noun,
  buttonVariant,
}: {
  plan?: ApiOrganisationPlanChoices
  label: string
  noun: string
  buttonVariant?: 'primary' | 'secondary'
}) {
  const targetPlan =
    plan === ApiOrganisationPlanChoices.Fr
      ? ApiOrganisationPlanChoices.Pr
      : ApiOrganisationPlanChoices.En
  return (
    <UpsellDialog
      title={`Upgrade to ${targetPlan === ApiOrganisationPlanChoices.Pr ? 'Pro' : 'Enterprise'} for more ${noun}`}
      targetPlan={targetPlan}
      buttonVariant={buttonVariant}
      buttonLabel={
        <span className="flex items-center gap-2 truncate">
          <FaPlus className="shrink-0" /> <span className="truncate">{label}</span>{' '}
          <PlanLabel plan={targetPlan} />
        </span>
      }
    />
  )
}

export function CreateAgentDialog({
  organisationId,
  onCreated,
}: {
  organisationId: string
  onCreated?: (agentId: string) => void
}) {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const { data: planData } = useQuery(GetOrganisationPlan, {
    variables: { organisationId },
    fetchPolicy: 'cache-and-network',
  })
  const maxAgents = planData?.organisationPlan?.maxAgents
  const atAgentLimit =
    typeof maxAgents === 'number' && (planData?.organisationPlan?.agentCount ?? 0) >= maxAgents
  const dialogRef = useRef<DialogHandle>(null)
  const [name, setName] = useState(generateAgentName)
  const [harnessType, setHarnessType] = useState('')
  const [createdAgent, setCreatedAgent] = useState<{
    id: string
    name: string
    workflowName: string
    token?: string
  } | null>(null)
  const [tokenCopied, setTokenCopied] = useState(false)
  // The setup token is shown once, so the dialog stays until it is copied.
  const awaitingCopy = !!createdAgent?.token && !tokenCopied
  const client = useApolloClient()
  const [createAgent, { loading }] = useMutation(CreateAgentOp)
  const [mintInitialToken, { loading: minting, reset: resetInitialToken }] =
    useMutation(MintAgentTokenOp)
  const selectedHarness = harnessType ? agentHarnessMeta(harnessType) : null
  const SelectedHarnessIcon = selectedHarness?.Icon
  const dialogTitle = createdAgent
    ? `Agent identity for ${createdAgent.name}'s ${createdAgent.workflowName} workflow`
    : 'Create AI Agent'

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    try {
      const result = await createAgent({
        variables: {
          organisationId,
          name: name.trim(),
          defaultWorkflowName: 'Default',
          harnessType,
        },
      })
      const created = result.data?.createAgent
      if (!created?.agent.id || !created.defaultWorkflow.id) {
        throw new Error('The Agent was created without its default Workflow')
      }
      let initialToken: string | undefined
      try {
        const tokenResult = await mintInitialToken({
          variables: {
            agentId: created.agent.id,
            workflowId: created.defaultWorkflow.id,
            name: 'Initial setup',
            expiresAt: null,
          },
          refetchQueries: ['GetAgentDetail'],
        })
        initialToken = tokenResult.data?.mintAgentToken?.minted.fullToken
      } catch (tokenError) {
        toast.error(
          `Agent created, but its setup token could not be generated: ${errorMessage(tokenError)}`
        )
      }
      setCreatedAgent({
        id: created.agent.id,
        name: created.agent.name,
        workflowName: created.defaultWorkflow.name,
        token: initialToken,
      })
      toast.success('AI Agent created')
    } catch (error) {
      showError(error)
    }
  }

  // The plan is refetched only when the dialog closes, so a created Agent's
  // one-time token stays on screen even when it used the last slot.
  if (atAgentLimit && !createdAgent)
    return <PlanLimitUpsell plan={organisation?.plan} label="Create Agent" noun="Agents" />

  return (
    <GenericDialog
      ref={dialogRef}
      title={dialogTitle}
      dialogTitle={
        <div className="flex min-w-0 items-center gap-2.5">
          {SelectedHarnessIcon && selectedHarness && (
            <span className="flex size-8 shrink-0 items-center justify-center rounded-lg border border-neutral-500/20 bg-neutral-500/5">
              <SelectedHarnessIcon
                role="img"
                aria-label={`${selectedHarness.label} harness`}
                className={`size-[18px] ${selectedHarness.iconClass}`}
              />
            </span>
          )}
          <h3 className="break-words text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
            {dialogTitle}
          </h3>
        </div>
      }
      size="md"
      dismissible={!awaitingCopy}
      buttonContent="Create Agent"
      buttonProps={{ icon: FaPlus }}
      onClose={() => {
        // Keep an unfinished draft when the dialog is dismissed. Only prepare
        // a fresh form after the Agent creation flow has completed.
        if (createdAgent) {
          setCreatedAgent(null)
          setTokenCopied(false)
          resetInitialToken()
          setName(generateAgentName())
          setHarnessType('')
          // Refresh the inventory only now: an earlier refetch swaps the page
          // out of its empty state and unmounts this dialog, which would hide
          // the one-time token reveal before it was read.
          client
            .refetchQueries({ include: ['GetAgents', 'GetAgentMesh', 'GetOrganisationPlan'] })
            .catch(() => undefined)
        }
      }}
    >
      {createdAgent ? (
        <div className="space-y-4 pt-4">
          {createdAgent.token ? (
            <AgentTokenReveal
              token={createdAgent.token}
              harnessType={harnessType}
              onCopied={() => setTokenCopied(true)}
              footer={
                <p className="text-xs text-neutral-500">
                  This setup token never expires. Revoke it from the Agent&apos;s Tokens tab when
                  you no longer need it.
                </p>
              }
            />
          ) : (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-300">
              The Agent was created without a setup token. Open its detail page to generate one.
            </div>
          )}
          <div className="flex items-center justify-end gap-3">
            {awaitingCopy && (
              <p className="text-2xs text-neutral-500">Copy the token to continue.</p>
            )}
            <Button
              type="button"
              icon={FaArrowRight}
              iconPosition="right"
              disabled={awaitingCopy}
              onClick={() => {
                const agentId = createdAgent.id
                dialogRef.current?.closeModal()
                onCreated?.(agentId)
              }}
            >
              Continue to Agent
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4 pt-4">
          <Input
            id="agent-name"
            label="Name"
            value={name}
            setValue={setName}
            required
            maxLength={64}
          />
          <div>
            <FieldLabel required>Harness</FieldLabel>
            <AgentHarnessPicker value={harnessType} onChange={setHarnessType} />
          </div>
          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              icon={FaPlus}
              isLoading={loading || minting}
              disabled={!name.trim() || !harnessType}
            >
              Create
            </Button>
          </div>
        </form>
      )}
    </GenericDialog>
  )
}

/** Inline rename, as on the service account page. A draft survives polling until saved or discarded. */
export function AgentNameField({
  agent,
  canUpdate,
}: {
  agent: { id: string; name: string }
  canUpdate: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [updateAgent, { loading }] = useMutation(UpdateAgentOp)
  const name = draft?.trim() || ''
  const changed = draft !== null && draft !== agent.name

  const save = async () => {
    if (!name) return
    try {
      await updateAgent({
        variables: { agentId: agent.id, name },
        refetchQueries: ['GetAgentDetail', 'GetAgents'],
        awaitRefetchQueries: true,
      })
      setDraft(null)
      toast.success('Agent renamed')
    } catch (error) {
      showError(error)
    }
  }

  if (!canUpdate) return <span className="block truncate font-medium">{agent.name}</span>

  // Edited in place in its Settings row: it reads as text until hovered or focused.
  return (
    <div className="group relative w-full max-w-md">
      <input
        aria-label="Agent name"
        className="custom -ml-2 w-full rounded-lg bg-transparent px-2 py-1 text-sm font-medium transition ease hover:bg-neutral-500/10 focus:bg-neutral-500/10 focus:outline-none"
        value={draft ?? agent.name}
        maxLength={64}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && changed) {
            event.preventDefault()
            void save()
          }
          if (event.key === 'Escape') setDraft(null)
        }}
      />
      {changed ? (
        <div className="absolute inset-y-0 right-0 flex items-center gap-1 backdrop-blur-sm">
          <Button variant="secondary" icon={FaTimes} onClick={() => setDraft(null)}>
            Discard
          </Button>
          <Button icon={FaCheck} isLoading={loading} disabled={!name} onClick={() => void save()}>
            Save
          </Button>
        </div>
      ) : (
        <FaEdit
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 right-2 my-auto text-neutral-500 opacity-0 transition ease group-hover:opacity-100"
        />
      )}
    </div>
  )
}

/** The harness picker in a dialog; `children` renders the trigger. */
export function AgentHarnessDialog({
  agent,
  children,
}: {
  agent: { id: string; harnessType: string }
  children: (open: () => void) => React.ReactNode
}) {
  const dialogRef = useRef<DialogHandle>(null)
  const current = agent.harnessType.toLowerCase()
  const [harnessType, setHarnessType] = useState(current)
  const [updateAgent, { loading }] = useMutation(UpdateAgentOp)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    try {
      await updateAgent({
        variables: { agentId: agent.id, harnessType },
        refetchQueries: ['GetAgentDetail', 'GetAgents'],
        awaitRefetchQueries: true,
      })
      toast.success('Harness updated')
      dialogRef.current?.closeModal()
    } catch (error) {
      showError(error)
    }
  }

  return (
    <>
      {children(() => dialogRef.current?.openModal())}
      <GenericDialog
        ref={dialogRef}
        title="Change harness"
        size="md"
        // Reset on open, not on prop changes: polling refreshes the Agent while the dialog is open.
        onOpen={() => setHarnessType(current)}
      >
        <form onSubmit={submit} className="space-y-4 pt-4">
          <AgentHarnessPicker value={harnessType} onChange={setHarnessType} />
          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              icon={FaCheck}
              isLoading={loading}
              disabled={harnessType === current}
            >
              Save harness
            </Button>
          </div>
        </form>
      </GenericDialog>
    </>
  )
}

export function DeleteAgentDialog({
  agentId,
  agentName,
  onDeleted,
}: {
  agentId: string
  agentName: string
  onDeleted: () => void
}) {
  const [deleteAgent] = useMutation(DeleteAgentOp)

  return (
    <ConfirmAgentAction
      title="Delete Agent"
      triggerVariant="danger"
      triggerProps={{ icon: FaTrashAlt }}
      description={`Delete ${agentName}? Its tokens will stop working, and pending or approved runtime access will be revoked. This cannot be undone.`}
      actionLabel="Delete"
      onConfirm={async () => {
        const result = await deleteAgent({
          variables: { agentId },
          refetchQueries: ['GetAgents', 'GetAgentMesh'],
          awaitRefetchQueries: true,
        })
        if (!result.data?.deleteAgent?.ok) throw new Error('The Agent could not be deleted')
        toast.success('Agent deleted')
        onDeleted()
      }}
    />
  )
}

export function MintAgentTokenDialog({
  agentId,
  workflows,
  harnessType,
  triggerVariant,
}: {
  agentId: string
  workflows: NamedItem[]
  harnessType?: string
  triggerVariant?: ButtonVariant
}) {
  const dialogRef = useRef<DialogHandle>(null)
  const [name, setName] = useState(generateAgentName)
  const [workflowId, setWorkflowId] = useState(workflows[0]?.id || '')
  const [expiryPreset, setExpiryPreset] = useState('none')
  const [customExpiry, setCustomExpiry] = useState('')
  const [revealedToken, setRevealedToken] = useState('')
  const [tokenCopied, setTokenCopied] = useState(false)
  // The token is shown once, so the dialog stays until it is copied.
  const awaitingCopy = !!revealedToken && !tokenCopied
  const [mint, { loading, reset: resetMint }] = useMutation(MintAgentTokenOp)

  useEffect(() => {
    if (!workflowId && workflows[0]) setWorkflowId(workflows[0].id)
  }, [workflowId, workflows])

  const close = () => {
    setRevealedToken('')
    setTokenCopied(false)
    resetMint()
    // Preserve an unsubmitted draft across dismissal. Once a token has been
    // generated, prepare a fresh form for the next token instead of reusing
    // the completed token's metadata.
    if (revealedToken) {
      setName(generateAgentName())
      setExpiryPreset('none')
      setCustomExpiry('')
    }
  }

  const tokenExpiry = () => {
    const preset = TOKEN_EXPIRY_PRESETS.find((option) => option.value === expiryPreset)
    if (preset?.seconds) return new Date(Date.now() + preset.seconds * 1000).toISOString()
    // Custom is date-only; the token stays valid through the selected day.
    if (expiryPreset === 'custom' && customExpiry)
      return new Date(`${customExpiry}T23:59:59`).toISOString()
    return null
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    try {
      const result = await mint({
        variables: {
          agentId,
          workflowId,
          name: name.trim(),
          expiresAt: tokenExpiry(),
        },
        refetchQueries: ['GetAgentDetail'],
      })
      const token = result.data?.mintAgentToken?.minted.fullToken
      if (!token) throw new Error('The token was not returned')
      setRevealedToken(token)
      toast.success('Agent token generated')
    } catch (error) {
      showError(error)
    }
  }

  return (
    <GenericDialog
      ref={dialogRef}
      title="Generate agent token"
      dialogTitle={
        <div className="min-w-0 pr-2">
          <h3 className="text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
            Generate agent token
          </h3>
          <p className="mt-1 max-w-md text-2xs leading-4 text-neutral-500">
            Agent tokens only authorize the Phase AI runtime for the selected Workflow. They read an
            app&apos;s secrets only through an app Connection granted to that Workflow.
          </p>
        </div>
      }
      size="md"
      dismissible={!awaitingCopy}
      onClose={close}
      buttonVariant={triggerVariant || 'secondary'}
      buttonContent="Generate token"
      buttonProps={{ icon: FaKey }}
    >
      {revealedToken ? (
        <div className="space-y-4 pt-4">
          <AgentTokenReveal
            token={revealedToken}
            harnessType={harnessType}
            onCopied={() => setTokenCopied(true)}
            footer={
              <p className="text-xs text-neutral-500">
                This token can use only the Phase AI runtime endpoints for its assigned Workflow,
                and the secrets of apps whose Connections are granted to that Workflow.
              </p>
            }
          />
          <div className="flex items-center justify-end gap-3">
            {awaitingCopy && <p className="text-2xs text-neutral-500">Copy the token to finish.</p>}
            <Button
              type="button"
              icon={FaCheck}
              disabled={awaitingCopy}
              onClick={() => dialogRef.current?.closeModal()}
            >
              Done
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4 pt-4">
          <Input
            id="token-name"
            label="Token name"
            value={name}
            setValue={setName}
            required
            maxLength={64}
          />
          <div>
            <FieldLabel required>Workflow</FieldLabel>
            <AgentSelect
              id="agent-token-workflow"
              value={workflowId}
              onChange={setWorkflowId}
              options={workflows.map((workflow) => ({
                value: workflow.id,
                label: workflow.name,
              }))}
              required
            />
          </div>
          <RadioGroup value={expiryPreset} onChange={setExpiryPreset} className="space-y-2">
            <RadioGroup.Label className="block text-xs text-neutral-500">Expires</RadioGroup.Label>
            <div className="flex flex-wrap items-center gap-2">
              {TOKEN_EXPIRY_PRESETS.map((option) => (
                <RadioGroup.Option
                  key={option.value}
                  value={option.value}
                  as={Button}
                  type="button"
                  variant={expiryPreset === option.value ? 'primary' : 'secondary'}
                >
                  {expiryPreset === option.value ? (
                    <FaCheckCircle className="text-emerald-500" />
                  ) : (
                    <FaCircle />
                  )}
                  {option.label}
                </RadioGroup.Option>
              ))}
            </div>
            {expiryPreset === 'custom' && (
              <Input
                type="date"
                min={new Date().toLocaleDateString('en-CA')}
                aria-label="Custom expiry date"
                value={customExpiry}
                setValue={setCustomExpiry}
              />
            )}
            <p className="text-xs text-neutral-500">
              {expiryPreset === 'none'
                ? 'The token never expires. You can revoke it at any time.'
                : expiryPreset === 'custom'
                  ? 'The token stays valid through the selected day.'
                  : `The token expires ${
                      TOKEN_EXPIRY_PRESETS.find((option) => option.value === expiryPreset)?.label
                    } from now.`}
            </p>
          </RadioGroup>
          <div className="flex justify-end pt-1">
            <Button
              type="submit"
              icon={FaKey}
              isLoading={loading}
              disabled={!name.trim() || !workflowId || (expiryPreset === 'custom' && !customExpiry)}
            >
              Generate token
            </Button>
          </div>
        </form>
      )}
    </GenericDialog>
  )
}

export function CreateWorkflowDialog({
  agentId,
  workflowCount,
}: {
  agentId: string
  workflowCount: number
}) {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const dialogRef = useRef<DialogHandle>(null)
  const [name, setName] = useState('')
  const [createWorkflow, { loading }] = useMutation(CreateAgentWorkflowOp)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    try {
      await createWorkflow({
        variables: { agentId, name: name.trim() },
        refetchQueries: ['GetAgentDetail'],
        awaitRefetchQueries: true,
      })
      toast.success('Workflow created')
      dialogRef.current?.closeModal()
      setName('')
    } catch (error) {
      showError(error)
    }
  }
  const maxWorkflows = organisation?.planDetail?.maxWorkflowsPerAgent
  if (typeof maxWorkflows === 'number' && workflowCount >= maxWorkflows)
    return (
      <PlanLimitUpsell
        plan={organisation?.plan}
        label="Workflow"
        noun="Workflows"
        buttonVariant="secondary"
      />
    )
  return (
    <GenericDialog
      ref={dialogRef}
      title="Create Workflow"
      size="sm"
      buttonVariant="secondary"
      buttonContent="Workflow"
      buttonProps={{ icon: FaPlus }}
    >
      <form onSubmit={submit} className="space-y-4 pt-4">
        <Input
          id="workflow-new-name"
          label="Name"
          value={name}
          setValue={setName}
          required
          maxLength={64}
        />
        <div className="flex justify-end">
          <Button type="submit" icon={FaPlus} isLoading={loading} disabled={!name.trim()}>
            Create Workflow
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}

export function EditWorkflowDialog({ workflow }: { workflow: { id: string; name: string } }) {
  const dialogRef = useRef<DialogHandle>(null)
  const [name, setName] = useState(workflow.name)
  const [updateWorkflow, { loading }] = useMutation(UpdateAgentWorkflowOp)

  const reset = () => {
    setName(workflow.name)
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    try {
      await updateWorkflow({
        variables: {
          workflowId: workflow.id,
          name: name.trim(),
        },
        refetchQueries: ['GetAgentDetail'],
        awaitRefetchQueries: true,
      })
      toast.success('Workflow updated')
      dialogRef.current?.closeModal()
    } catch (error) {
      showError(error)
    }
  }

  return (
    <GenericDialog
      ref={dialogRef}
      title="Edit Workflow"
      size="sm"
      buttonVariant="ghost"
      buttonContent="Edit"
      buttonProps={{ icon: FaEdit }}
      onClose={reset}
    >
      <form onSubmit={submit} className="space-y-4 pt-4">
        <Input
          id={`workflow-${workflow.id}-name`}
          label="Name"
          value={name}
          setValue={setName}
          required
          maxLength={64}
        />
        <div className="flex justify-end">
          <Button type="submit" icon={FaCheck} isLoading={loading} disabled={!name.trim()}>
            Save Workflow
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}

export function GrantWorkflowDialog({
  workflowId,
  connections,
  initialConnectionId,
  triggerLabel = 'Add Connection',
  onDone,
}: {
  workflowId: string
  connections: Array<NamedItem & { serviceType: string }>
  credentials?: Array<NamedItem & { serviceType: string }>
  /** The Connection the dialog starts on, for granting one again. */
  initialConnectionId?: string
  triggerLabel?: string
  /** Notifies embedding views (e.g. the Overview mesh) that run queries the mutation does not refetch by name. */
  onDone?: () => void
}) {
  const dialogRef = useRef<DialogHandle>(null)
  const startId = connections.some((connection) => connection.id === initialConnectionId)
    ? initialConnectionId!
    : connections[0]?.id || ''
  const [connectionId, setConnectionId] = useState(startId)
  const [ends, setEnds] = useState<AccessEnds>(UNTIL_REVOKED)
  const [grant, { loading }] = useMutation(GrantAgentWorkflowOp)
  // A chosen Connection that disappears is cleared, never swapped for another: the expiry
  // was picked for it. Until then, an empty choice follows the first Connection to load.
  const cleared = useRef(false)
  useEffect(() => {
    if (connectionId && !connections.some((connection) => connection.id === connectionId)) {
      cleared.current = true
      setConnectionId('')
    } else if (!connectionId && !cleared.current && startId) setConnectionId(startId)
  }, [connections, connectionId, startId])
  // Why the last click was refused, until the choice changes.
  const [refused, setRefused] = useState('')
  const [failure, setFailure] = useState('')
  const problem = accessEndsValue(ends).problem || refused
  const changeEnds = (next: AccessEnds) => {
    setRefused('')
    setEnds(next)
  }
  const reset = () => changeEnds(UNTIL_REVOKED)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setFailure('')
    // Worked out again now, so "1 hour" counts from the click, and a custom time that has
    // passed while the dialog was open is refused.
    const fresh = accessEndsGrantArgs(ends)
    if (!fresh.args) {
      setRefused(fresh.problem)
      return
    }
    try {
      await grant({
        // An expiry left out is left alone, which for a new grant means none: only
        // "until revoked" leaves it out.
        variables: {
          workflowId,
          connectionId,
          // Refused if the Workflow was given this Connection since the dialog opened.
          createOnly: true,
          ...fresh.args,
        },
        refetchQueries: ['GetAgentDetail'],
        awaitRefetchQueries: true,
      })
      toast.success('Connection granted to Workflow')
      onDone?.()
      reset()
      dialogRef.current?.closeModal()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : 'The operation could not be completed')
    }
  }
  return (
    <GenericDialog
      ref={dialogRef}
      title="Grant Connection"
      size="md"
      buttonVariant="secondary"
      buttonContent={triggerLabel}
      buttonProps={{ icon: FaPlus, disabled: !connections.length }}
      onOpen={() => {
        reset()
        setFailure('')
        cleared.current = false
        if (initialConnectionId || !connectionId) setConnectionId(startId)
      }}
    >
      <form onSubmit={submit} className="space-y-4 pt-4">
        <div>
          <FieldLabel required>Connection</FieldLabel>
          <AgentSelect
            id="workflow-grant-connection"
            value={connectionId}
            onChange={setConnectionId}
            options={connections.map((item) => ({
              value: item.id,
              label: `${item.name} (${agentServiceMeta(item.serviceType).label})`,
            }))}
            required
          />
        </div>
        <AccessEndsField id="workflow-grant-ends" value={ends} onChange={changeEnds} />
        <p className="text-xs text-neutral-500">
          {isAppConnection(
            connections.find((connection) => connection.id === connectionId)?.serviceType
          )
            ? `This Workflow can use the app's secrets in the Connection's environments, as its access rules allow. ${TOKEN_HOLDERS_LINE}`
            : 'This Workflow uses the third-party credentials bound to the selected Connection.'}
        </p>
        {(problem || failure) && (
          <p role="alert" className="text-xs text-red-600 dark:text-red-400">
            {problem || failure}
          </p>
        )}
        <div className="flex justify-end">
          <Button
            type="submit"
            icon={FaPlus}
            isLoading={loading}
            disabled={!connectionId || !!problem}
          >
            Grant access
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}

export function DenyAgentRequestDialog({
  requestId,
  onDeny,
}: {
  requestId: string
  onDeny: (note: string) => Promise<void>
}) {
  const dialogRef = useRef<DialogHandle>(null)
  const [note, setNote] = useState('')
  const [loading, setLoading] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setLoading(true)
    try {
      await onDeny(note.trim())
      dialogRef.current?.closeModal()
    } catch (error) {
      showError(error)
    } finally {
      setLoading(false)
    }
  }
  return (
    <GenericDialog
      ref={dialogRef}
      title="Deny change request"
      size="sm"
      buttonVariant="danger"
      buttonContent="Deny"
      buttonProps={{ icon: FaTimes }}
      onOpen={() => setNote('')}
    >
      <form onSubmit={submit} className="space-y-4 pt-4">
        <p className="text-sm text-neutral-600 dark:text-neutral-400">
          The Agent will receive a denied result and can ask for another path.
        </p>
        <Textarea
          id={`deny-${requestId}-note`}
          label="Note to the Agent (optional)"
          rows={3}
          maxLength={20000}
          value={note}
          setValue={setNote}
        />
        <div className="flex justify-end">
          <Button type="submit" variant="danger" icon={FaTimes} isLoading={loading}>
            Deny
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}

export function ConfirmAgentAction({
  title,
  description,
  actionLabel,
  onConfirm,
  danger = true,
  triggerVariant,
  triggerProps,
}: {
  title: string
  description: string
  actionLabel: string
  onConfirm: () => Promise<void>
  danger?: boolean
  triggerVariant?: ButtonVariant
  triggerProps?: ButtonProps
}) {
  const dialogRef = useRef<DialogHandle>(null)
  const [loading, setLoading] = useState(false)
  const icon = triggerProps?.icon ?? (danger ? FaTimes : FaUnlink)
  const run = async () => {
    setLoading(true)
    try {
      await onConfirm()
      dialogRef.current?.closeModal()
    } catch (error) {
      showError(error)
    } finally {
      setLoading(false)
    }
  }
  return (
    <GenericDialog
      ref={dialogRef}
      title={title}
      size="sm"
      buttonVariant={triggerVariant || 'ghost'}
      buttonProps={{ ...triggerProps, icon }}
      buttonContent={actionLabel}
    >
      <div className="space-y-4 pt-4">
        <p className="text-sm text-neutral-600 dark:text-neutral-400">{description}</p>
        <div className="flex justify-end">
          <Button
            type="button"
            variant={danger ? 'danger' : 'warning'}
            icon={icon}
            isLoading={loading}
            onClick={run}
          >
            {actionLabel}
          </Button>
        </div>
      </div>
    </GenericDialog>
  )
}
