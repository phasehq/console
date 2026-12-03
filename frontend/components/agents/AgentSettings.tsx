'use client'

import clsx from 'clsx'
import Link from 'next/link'
import { FaExternalLinkAlt, FaPause, FaPlay, FaServer } from 'react-icons/fa'
import { Button } from '@/components/common/Button'
import CopyButton from '@/components/common/CopyButton'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { agentHarnessMeta } from '@/components/agents/AgentBrandIcons'
import {
  AgentHarnessDialog,
  AgentNameField,
  DeleteAgentDialog,
} from '@/components/agents/AgentDialogs'
import {
  TRY_PROMPT_BOX,
  TRY_PROMPT_STRIP,
  TryPromptBody,
} from '@/components/agents/AgentTryPrompts'
import { AgentBadge, AgentTime, agentCardSurface } from '@/components/agents/AgentUI'
import { CREDENTIAL_FORMATS } from '@/utils/agents/credentialFormats'
import { STORED_SECRET_COVERAGE } from '@/utils/agents/storedSecretCoverage'
import { FORMAT_CANARY_TRY } from '@/utils/agents/tryPrompts'

type SettingsAgent = {
  id: string
  name: string
  harnessType: string
  createdAt?: string | null
  lastSeenAt?: string | null
  detectCredentialFormats?: boolean | null
  createdBy?: { fullName?: string | null; email?: string | null } | null
}

const LEAK_PROTECTION_DOCS = 'https://docs.phase.dev/cli/ai#which-values-phase-knows'

const readableDate = (value?: string | null) => {
  if (!value) return 'At an unknown time'
  const date = new Date(value)
  return `${date.toDateString()}, ${date.toLocaleTimeString()}`
}

/** A section's heading, as the Agent's other tabs head theirs. */
function SectionHeader({ title, description }: { title: string; description: string }) {
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="mt-1 text-xs text-neutral-500">{description}</p>
    </div>
  )
}

/** One setting: its name on the left, its value and any action on the right. */
function SettingRow({
  label,
  action,
  children,
}: {
  label: string
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-center sm:gap-4">
      <dt className="w-32 shrink-0 text-xs text-neutral-500">{label}</dt>
      <dd className="flex min-w-0 flex-1 items-center justify-between gap-3 text-sm">
        <div className="min-w-0 flex-1">{children}</div>
        {action && <div className="shrink-0">{action}</div>}
      </dd>
    </div>
  )
}

/** One thing leak protection looks for: its name and what it covers, then its state or switch. */
function ProtectionRow({
  title,
  description,
  docsHref,
  control,
  children,
}: {
  title: string
  description: string
  /** The docs page that says in full what this row covers. */
  docsHref?: string
  control: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <div className="px-4 py-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="text-sm font-medium">{title}</div>
          <p className="mt-0.5 text-xs text-neutral-500">{description}</p>
          {docsHref && (
            <Link
              href={docsHref}
              target="_blank"
              rel="noreferrer"
              className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-emerald-600 hover:text-emerald-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-emerald-400"
            >
              How Phase finds these values
              <FaExternalLinkAlt aria-hidden="true" className="text-2xs" />
            </Link>
          )}
        </div>
        <div className="shrink-0">{control}</div>
      </div>
      {children}
    </div>
  )
}

/** The Agent's Settings tab: what it is, what Phase keeps from its model, how its credentials are kept, and the switches that stop it. */
export function AgentSettings({
  agent,
  active,
  canUpdate,
  canDelete,
  updating,
  logsHref,
  onToggleStatus,
  onToggleFormats,
  onDeleted,
}: {
  agent: SettingsAgent
  active: boolean
  canUpdate: boolean
  canDelete: boolean
  updating: boolean
  /** The Agent's Logs tab, where a replaced check value shows. */
  logsHref: string
  onToggleStatus: () => void
  onToggleFormats: () => void
  onDeleted: () => void
}) {
  const harness = agentHarnessMeta(agent.harnessType)
  const HarnessIcon = harness.Icon
  const creator = agent.createdBy?.fullName || agent.createdBy?.email || 'Unknown'
  const formats = !!agent.detectCredentialFormats

  return (
    <div className="space-y-8">
      <section aria-label="Agent" className="space-y-3">
        <SectionHeader
          title="Agent"
          description="Its name, its ID, the AI tool it runs in, and who made it."
        />
        <dl className={clsx(agentCardSurface(), 'divide-y divide-neutral-500/15')}>
          <SettingRow label="Name">
            <AgentNameField agent={agent} canUpdate={canUpdate} />
          </SettingRow>
          <SettingRow label="Agent ID">
            {/* Offsets the ghost button's padding so the ID lines up with the other values. */}
            <div className="-ml-3">
              <CopyButton value={agent.id} buttonVariant="ghost" title="Copy Agent ID to clipboard">
                <span className="break-all font-mono text-xs text-neutral-500">{agent.id}</span>
              </CopyButton>
            </div>
          </SettingRow>
          <SettingRow
            label="Harness"
            action={
              canUpdate && (
                <AgentHarnessDialog agent={agent}>
                  {(open) => (
                    <Button variant="secondary" aria-label="Change harness" onClick={open}>
                      Change
                    </Button>
                  )}
                </AgentHarnessDialog>
              )
            }
          >
            <span className="flex items-center gap-2 font-medium">
              <HarnessIcon
                aria-hidden="true"
                className={clsx('size-4 shrink-0', harness.iconClass)}
              />
              {harness.label}
            </span>
          </SettingRow>
          <SettingRow label="Created">
            {readableDate(agent.createdAt)} by {creator}
          </SettingRow>
          <SettingRow label="Last seen">
            {agent.lastSeenAt ? <AgentTime value={agent.lastSeenAt} /> : 'Never seen'}
          </SettingRow>
        </dl>
      </section>

      <section aria-label="Leak protection" className="space-y-3">
        <SectionHeader
          title="Leak protection"
          description="What Phase replaces in what this Agent's AI tool sends to its model, before the model sees it."
        />
        <div className={clsx(agentCardSurface(), 'divide-y divide-neutral-500/15')}>
          <ProtectionRow
            title="Secrets stored in Phase"
            description="Phase keeps an inventory of the secrets the Phase CLI fetches on the machine this Agent runs on, and automatically replaces their values before they reach the model. Phase's own tokens are always replaced too."
            docsHref={LEAK_PROTECTION_DOCS}
            control={<AgentBadge tone="green">Always on</AgentBadge>}
          >
            <dl className="mt-3 space-y-2">
              {STORED_SECRET_COVERAGE.map(({ label, badges, text }) => (
                <div key={label} className="flex flex-col gap-1 sm:flex-row sm:gap-4">
                  <dt className="w-32 shrink-0 pt-0.5 text-xs text-neutral-500">{label}</dt>
                  <dd className="flex min-w-0 flex-wrap items-start gap-1 text-xs">
                    {badges?.map((name) => <AgentBadge key={name}>{name}</AgentBadge>)}
                    {text}
                  </dd>
                </div>
              ))}
            </dl>
          </ProtectionRow>
          <ProtectionRow
            title="Known credential formats"
            description="Also replace values that have the format of a well-known service's credentials, even when they are not stored in Phase. While this is off, a value that only looks like a credential, such as the password in a development connection string, is left alone."
            control={
              <ToggleSwitch
                value={formats}
                onToggle={onToggleFormats}
                disabled={!canUpdate || updating}
                label="Known credential formats"
              />
            }
          >
            <dl className="mt-3 space-y-2">
              {CREDENTIAL_FORMATS.map(({ group, formats: names }) => (
                <div key={group} className="flex flex-col gap-1 sm:flex-row sm:gap-4">
                  <dt className="w-32 shrink-0 pt-0.5 text-xs text-neutral-500">{group}</dt>
                  <dd className="flex min-w-0 flex-wrap items-start gap-1">
                    {names.map((name) => (
                      <AgentBadge key={name}>{name}</AgentBadge>
                    ))}
                  </dd>
                </div>
              ))}
            </dl>
            <div className={clsx(TRY_PROMPT_BOX, 'mt-4')}>
              <div className={TRY_PROMPT_STRIP}>
                <span className="px-3.5 py-2.5 text-xs font-medium">{FORMAT_CANARY_TRY.name}</span>
              </div>
              <TryPromptBody item={FORMAT_CANARY_TRY} logsHref={logsHref} />
            </div>
          </ProtectionRow>
        </div>
      </section>

      <section aria-label="Encryption" className="space-y-3">
        <SectionHeader title="Encryption" description="How Phase keeps this Agent's credentials." />
        <div className="flex items-start gap-3 rounded-lg bg-sky-400/10 p-3 ring-1 ring-inset ring-sky-400/20">
          <FaServer
            aria-hidden="true"
            className="mt-0.5 size-4 shrink-0 text-sky-600 dark:text-sky-500"
          />
          <div className="min-w-0">
            <div className="text-sm font-medium text-sky-600 dark:text-sky-500">
              Server-side KMS
            </div>
            <p className="mt-0.5 text-xs text-neutral-500">
              The credentials of the Connections this Agent uses are encrypted on the server, and
              Phase releases them only to the Phase proxy running a Workflow they are granted to.
            </p>
          </div>
        </div>
      </section>

      {(canUpdate || canDelete) && (
        <section aria-label="Danger Zone" className="space-y-3">
          <SectionHeader
            title="Danger Zone"
            description="These actions take effect immediately and may cut off work in progress."
          />
          {canUpdate && (
            // Disabling is reversible, so its row is a plain one and only its button is amber.
            <div className="flex flex-col gap-3 rounded-lg p-3 ring-1 ring-inset ring-neutral-500/20 sm:flex-row sm:items-center sm:justify-between">
              {active ? (
                <div className="min-w-0 space-y-1.5">
                  <div>
                    <div className="text-sm font-medium">Disable Agent</div>
                    <p className="text-xs text-neutral-500">
                      For emergencies: stop this Agent everywhere at once, for example when one of
                      its tokens may have leaked, or it is doing something it should not.
                    </p>
                  </div>
                  <ul className="list-disc space-y-0.5 pl-4 text-xs text-neutral-500">
                    <li>
                      Its tokens are refused straight away, and so is anyone running its Workflows
                      with their own login.
                    </li>
                    <li>
                      Phase proxies already running for it stop handing out credentials within 15
                      seconds.
                    </li>
                  </ul>
                </div>
              ) : (
                <div className="min-w-0">
                  <div className="text-sm font-medium">Enable Agent</div>
                  <p className="text-xs text-neutral-500">
                    Its tokens and Workflows work again, with everything as it was. Proxies that
                    stopped while it was disabled start again the next time they are run.
                  </p>
                </div>
              )}
              {/* Never squeezed: a squeezed button cuts its label off. */}
              <span className="shrink-0">
                <Button
                  variant={active ? 'warning' : 'primary'}
                  icon={active ? FaPause : FaPlay}
                  isLoading={updating}
                  onClick={onToggleStatus}
                >
                  {active ? 'Disable' : 'Enable'}
                </Button>
              </span>
            </div>
          )}
          {canDelete && (
            <div className="flex flex-col gap-3 rounded-lg bg-red-400/10 p-3 ring-1 ring-inset ring-red-500/40 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <div className="text-sm font-medium text-red-400">Delete Agent</div>
                <p className="text-xs text-neutral-500">
                  Permanently delete this Agent, its Workflows and its tokens. This cannot be
                  undone.
                </p>
              </div>
              <span className="shrink-0">
                <DeleteAgentDialog
                  agentId={agent.id}
                  agentName={agent.name}
                  onDeleted={onDeleted}
                />
              </span>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
