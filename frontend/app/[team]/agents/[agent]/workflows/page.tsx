'use client'

import { useMutation } from '@apollo/client'
import clsx from 'clsx'
import Link from 'next/link'
import { FaKey, FaLayerGroup, FaPlug, FaTerminal, FaTimes, FaTrashAlt } from 'react-icons/fa'
import { toast } from 'react-toastify'
import { isCustomConnection } from '@/utils/agents/httpDefinition'
import { isAppConnection } from '@/utils/agents/appAccess'
import { agentsPath } from '@/utils/agents/routes'
import {
  DeleteAgentWorkflowOp,
  RevokeAgentWorkflowGrantOp,
} from '@/graphql/mutations/agents/manageAgents.gql'
import CopyButton from '@/components/common/CopyButton'
import { agentServiceMeta } from '@/components/agents/AgentBrandIcons'
import {
  EditGrantExpiryDialog,
  ExpiredConnections,
  GrantExpiryText,
  GrantTemporaryAllows,
  readExpiredConnections,
} from '@/components/agents/AgentGrantExtras'
import { WorkflowContext } from '@/components/agents/AgentWorkflowContext'
import { agentRequestKindLabel, normalizeAgentEnum } from '@/components/agents/AgentEnums'
import type { MeshRequestChip } from '@/components/agents/AgentMeshUtils'
import {
  ConfirmAgentAction,
  CreateWorkflowDialog,
  EditWorkflowDialog,
  GrantWorkflowDialog,
} from '@/components/agents/AgentDialogs'
import {
  AgentBadge,
  AgentEmpty,
  AgentRequestDeadline,
  AgentRequestKindIcon,
  AgentRequestReviewLink,
  agentCardSurface,
  agentRowActions,
  humanizeAgentValue,
} from '@/components/agents/AgentUI'
import { AppEnvironments, WithheldApp } from '@/components/agents/WithheldAsset'
import { useAgentDetail, type AgentDetailGrant } from '@/components/agents/AgentDetailContext'

const WORKFLOW_STARTER_PROMPT = `Help me connect this workflow to AWS or PostgreSQL through Phase.
Request the least-privileged credentials to add or migrate through the Phase request flow, then wait for my approval.
After approval, verify access with \`aws sts get-caller-identity\` or \`psql -c "SELECT current_user, current_database();"\`.`

/** A pending request in its Workflow, in the grant row's columns. */
function PendingRequestRow({
  request,
  team,
  now,
}: {
  request: MeshRequestChip
  team: string
  now: number
}) {
  return (
    <li className="grid items-center gap-x-4 gap-y-1 bg-amber-500/10 px-4 py-1.5 text-xs sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)_9rem_13rem]">
      <span className="flex min-w-0 items-center gap-2 font-medium">
        <AgentRequestKindIcon kind={request.kind} />
        <span className="truncate">{request.targetLabel}</span>
      </span>
      {/* Wraps rather than truncating, so the deadline stays readable. */}
      <span className="min-w-0 text-amber-800 dark:text-amber-300">
        {agentRequestKindLabel(request.kind)} · <AgentRequestDeadline request={request} now={now} />
      </span>
      <span>
        <AgentBadge tone="amber">Pending</AgentBadge>
      </span>
      <span className="flex justify-end">
        <AgentRequestReviewLink team={team} requestId={request.id} />
      </span>
    </li>
  )
}

/** The Agent's Workflows, each with its Connection grants and pending requests. */
export default function AgentWorkflowsPage() {
  const {
    team,
    agent,
    workflows,
    pendingRequests,
    connections,
    now,
    permissions: { canReadAssets, canCreateWorkflow, canUpdateWorkflow, canDeleteWorkflow },
  } = useAgentDetail()
  const [revokeGrant] = useMutation(RevokeAgentWorkflowGrantOp)
  const [deleteWorkflow] = useMutation(DeleteAgentWorkflowOp)
  const requestsByWorkflow = new Map<string, MeshRequestChip[]>()
  for (const request of pendingRequests) {
    if (!request.workflowId) continue
    requestsByWorkflow.set(request.workflowId, [
      ...(requestsByWorkflow.get(request.workflowId) || []),
      request,
    ])
  }
  // Active Connections a Workflow has no grant of.
  const grantableConnections = (grants: AgentDetailGrant[]) =>
    connections.filter(
      (connection: { id: string; state: string; serviceType: string; app?: unknown }) =>
        normalizeAgentEnum(connection.state) === 'ACTIVE' &&
        // An app Connection whose app was deleted reaches nothing; one whose app the viewer
        // cannot access is not theirs to grant.
        !(isAppConnection(connection.serviceType) && !connection.app) &&
        !grants.some((grant) => grant.connection.id === connection.id)
    )
  const anyGrants = workflows.some((workflow) => workflow.grants.some(Boolean))

  return (
    <div className="space-y-4">
      {workflows.length === 0 ? (
        <AgentEmpty
          title="No Workflows yet"
          subtitle="Every Agent needs at least one active workflow."
        >
          {canCreateWorkflow ? (
            <CreateWorkflowDialog agentId={agent.id} workflowCount={agent.workflowCount} />
          ) : (
            <></>
          )}
        </AgentEmpty>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-neutral-500">
              Each Workflow has its own tokens and Connection grants.
            </p>
            {canCreateWorkflow && (
              <CreateWorkflowDialog agentId={agent.id} workflowCount={agent.workflowCount} />
            )}
          </div>
          <div className="space-y-3">
            {workflows.map((workflow) => {
              const grants = workflow.grants.filter((grant): grant is AgentDetailGrant => !!grant)
              const requests = requestsByWorkflow.get(workflow.id) || []
              const expiredConnections = readExpiredConnections(workflow.expiredConnections)
              return (
                // Header and rows share the card's padding, so Delete lines up with Revoke.
                <section
                  key={workflow.id}
                  aria-label={`${workflow.name} Workflow`}
                  className={clsx(agentCardSurface(), 'group/workflow overflow-hidden')}
                >
                  <div className="flex items-center justify-between gap-4 border-b border-neutral-500/20 px-4 py-2">
                    <div className="flex min-w-0 items-center gap-1">
                      <h3 className="truncate text-sm font-semibold">{workflow.name}</h3>
                      <CopyButton
                        value={workflow.id}
                        buttonVariant="ghost"
                        title="Copy Workflow ID"
                      >
                        <span className="font-mono text-2xs text-neutral-500">
                          {workflow.id.slice(0, 8)}
                        </span>
                      </CopyButton>
                    </div>
                    {/* Shown on hover, like row actions on other pages. */}
                    <div
                      className={clsx('flex shrink-0 items-center gap-1', agentRowActions.workflow)}
                    >
                      {canUpdateWorkflow && canReadAssets && (
                        <GrantWorkflowDialog
                          workflowId={workflow.id}
                          connections={grantableConnections(grants)}
                        />
                      )}
                      {canUpdateWorkflow && <EditWorkflowDialog workflow={workflow} />}
                      {canDeleteWorkflow && workflows.length > 1 && (
                        <ConfirmAgentAction
                          title="Delete Workflow"
                          description="Its tokens, grants, and config values will be revoked."
                          actionLabel="Delete"
                          triggerVariant="danger"
                          triggerProps={{ icon: FaTrashAlt }}
                          onConfirm={async () => {
                            await deleteWorkflow({
                              variables: { workflowId: workflow.id },
                              refetchQueries: ['GetAgentDetail'],
                              awaitRefetchQueries: true,
                            })
                            toast.success('Workflow deleted')
                          }}
                        />
                      )}
                    </div>
                  </div>
                  {!canReadAssets && requests.length === 0 ? (
                    <p className="px-4 py-2.5 text-xs text-neutral-500">
                      Connection metadata is restricted for your role.
                    </p>
                  ) : canReadAssets && grants.length === 0 && requests.length === 0 ? (
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-4 py-2 text-xs text-neutral-500">
                      <FaPlug aria-hidden="true" className="shrink-0" />
                      No Connections granted. This Workflow cannot use third-party credentials yet.
                      {anyGrants && (
                        <CopyButton
                          value={WORKFLOW_STARTER_PROMPT}
                          buttonVariant="ghost"
                          title="Copy example prompt"
                        >
                          <span className="flex items-center gap-1.5">
                            <FaTerminal aria-hidden="true" /> Copy setup prompt
                          </span>
                        </CopyButton>
                      )}
                    </div>
                  ) : (
                    <>
                      <ul className="divide-y divide-neutral-500/10">
                        {requests.map((request) => (
                          <PendingRequestRow
                            key={request.id}
                            request={request}
                            team={team}
                            now={now}
                          />
                        ))}
                        {/* Requests only need request access; grants need Connection access. */}
                        {(canReadAssets ? grants : []).map((grant) => {
                          const service = agentServiceMeta(grant.connection.serviceType)
                          const credential = grant.connection.authentication
                          const appSecrets = isAppConnection(grant.connection.serviceType)
                          // Where other grants name the credential, an app grant names
                          // the app and its environments, as far as the viewer may see them.
                          const appTarget = appSecrets ? (
                            grant.appRestricted ? (
                              <WithheldApp />
                            ) : grant.app ? (
                              <>
                                {grant.app.name} ·{' '}
                                <AppEnvironments
                                  environments={grant.environments ?? []}
                                  hiddenEnvironmentCount={grant.hiddenEnvironmentCount}
                                />
                              </>
                            ) : (
                              'App deleted'
                            )
                          ) : null
                          return (
                            <li
                              key={grant.id}
                              className="group/grant grid items-center gap-x-4 gap-y-1 px-4 py-1 text-xs sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)_9rem_13rem]"
                            >
                              <Link
                                href={agentsPath(team, 'connections')}
                                title={`Manage ${grant.connection.name}`}
                                className="flex min-w-0 items-center gap-2 font-medium hover:text-emerald-500"
                              >
                                <service.Icon
                                  aria-hidden="true"
                                  className={clsx('size-4 shrink-0', service.iconClass)}
                                />
                                <span className="truncate">{grant.connection.name}</span>
                              </Link>
                              {appSecrets ? (
                                <span className="flex min-w-0 items-center gap-1.5 text-neutral-500">
                                  <FaLayerGroup aria-hidden="true" className="shrink-0" />
                                  <span className="truncate">{appTarget}</span>
                                </span>
                              ) : (
                                <span
                                  className="flex min-w-0 items-center gap-1.5 text-neutral-500"
                                  title="Integration credentials"
                                >
                                  <FaKey aria-hidden="true" className="shrink-0" />
                                  <span className="truncate">
                                    {credential?.name ||
                                      (isCustomConnection(grant.connection.serviceType)
                                        ? 'Sealed secret'
                                        : 'Credentials needed')}
                                    {credential?.provider?.name && ` · ${credential.provider.name}`}
                                  </span>
                                </span>
                              )}
                              <span>
                                <AgentBadge
                                  tone={
                                    normalizeAgentEnum(grant.connection.state) === 'ACTIVE'
                                      ? 'green'
                                      : 'amber'
                                  }
                                >
                                  {humanizeAgentValue(grant.connection.state)}
                                </AgentBadge>
                              </span>
                              <span
                                className={clsx(
                                  'flex items-center justify-end',
                                  agentRowActions.grant
                                )}
                              >
                                <GrantTemporaryAllows grant={grant} canRemove={canUpdateWorkflow} />
                                {canUpdateWorkflow && (
                                  <EditGrantExpiryDialog workflowId={workflow.id} grant={grant} />
                                )}
                                {canUpdateWorkflow && (
                                  <ConfirmAgentAction
                                    title="Revoke Workflow grant"
                                    description="This Workflow will immediately lose access to this Connection."
                                    actionLabel="Revoke"
                                    triggerVariant="danger"
                                    triggerProps={{ icon: FaTimes }}
                                    onConfirm={async () => {
                                      await revokeGrant({
                                        variables: { grantId: grant.id },
                                        refetchQueries: ['GetAgentDetail'],
                                        awaitRefetchQueries: true,
                                      })
                                      toast.success('Workflow grant revoked')
                                    }}
                                  />
                                )}
                              </span>
                              {grant.expiresAt && (
                                <span className="flex flex-wrap items-center gap-x-3 sm:col-span-full">
                                  <GrantExpiryText expiresAt={grant.expiresAt} />
                                </span>
                              )}
                            </li>
                          )
                        })}
                      </ul>
                      {!canReadAssets && (
                        <p className="border-t border-neutral-500/10 px-4 py-2 text-xs text-neutral-500">
                          Connection metadata is restricted for your role.
                        </p>
                      )}
                    </>
                  )}
                  {canReadAssets && (
                    <ExpiredConnections
                      workflowId={workflow.id}
                      expired={expiredConnections}
                      grantable={grantableConnections(grants)}
                      canGrant={canUpdateWorkflow}
                    />
                  )}
                  <WorkflowContext workflow={workflow} canEdit={canUpdateWorkflow} />
                </section>
              )
            })}
          </div>
          {canReadAssets && !anyGrants && (
            <div className="rounded-xl border border-neutral-500/20 bg-zinc-950 px-4 py-3.5 text-zinc-100">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-medium">
                  <FaTerminal className="shrink-0 text-emerald-400" aria-hidden="true" />
                  Try this in your Agent
                </div>
                <CopyButton
                  value={WORKFLOW_STARTER_PROMPT}
                  buttonVariant="secondary"
                  title="Copy example prompt"
                />
              </div>
              <p className="mt-3 whitespace-pre-wrap break-words font-mono text-[11px] leading-5 text-zinc-300">
                {WORKFLOW_STARTER_PROMPT}
              </p>
            </div>
          )}
        </>
      )}
    </div>
  )
}
