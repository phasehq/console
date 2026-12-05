'use client'

import { Fragment, use, useContext, useEffect, useState } from 'react'
import { Tab } from '@headlessui/react'
import { useQuery } from '@apollo/client'
import clsx from 'clsx'
import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { FaChevronLeft } from 'react-icons/fa'
import { organisationContext } from '@/contexts/organisationContext'
import { userHasPermission } from '@/utils/access/permissions'
import { userHasOrganisationAgentPermission } from '@/utils/access/agents'
import { agentPath, agentsPath, type AgentPageSegment } from '@/utils/agents/routes'
import { GetAgentDetail } from '@/graphql/queries/agents/getAgentDetail.gql'
import { GetAgentAssets } from '@/graphql/queries/agents/getAgentAssets.gql'
import CopyButton from '@/components/common/CopyButton'
import { agentHarnessMeta } from '@/components/agents/AgentBrandIcons'
import { useAgentGlobalAccessMembers } from '@/components/agents/AgentMembers'
import { isAgentActive, sortAgentWorkflows } from '@/components/agents/AgentEnums'
import {
  byRequestDeadline,
  meshRequestChip,
  type MeshRequestChip,
} from '@/components/agents/AgentMeshUtils'
import { MintAgentTokenDialog } from '@/components/agents/AgentDialogs'
import {
  AgentBadge,
  AgentDetailSkeleton,
  AgentEmpty,
  AgentError,
  humanizeAgentValue,
} from '@/components/agents/AgentUI'
import {
  AgentDetailContext,
  type AgentDetail,
  type AgentDetailWorkflow,
} from '@/components/agents/AgentDetailContext'

/** The Agent's tabs: the Overview at the Agent's own address, each other one a page under it. */
const AGENT_TABS: Array<{ name: string; segment: AgentPageSegment }> = [
  { name: 'Overview', segment: '' },
  { name: 'Workflows', segment: 'workflows' },
  { name: 'Logs', segment: 'logs' },
  { name: 'Tokens', segment: 'tokens' },
  { name: 'Members', segment: 'members' },
  { name: 'Settings', segment: 'settings' },
]

/** The open tab: the path's segment after the Agent's ID, as an App's tabs read theirs. */
const tabIndexOf = (pathname: string | null) => {
  const segment = pathname?.split('/')[4] ?? ''
  return Math.max(
    0,
    AGENT_TABS.findIndex((tab) => tab.segment === segment)
  )
}

/** An Agent: its header and tabs, and the data every tab reads. */
export default function AgentLayout(props: {
  params: Promise<{ team: string; agent: string }>
  children: React.ReactNode
}) {
  const params = use(props.params)
  const pathname = usePathname()
  const [selectedTab, setSelectedTab] = useState(() => tabIndexOf(pathname))
  useEffect(() => setSelectedTab(tabIndexOf(pathname)), [pathname])
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const organisationPermissions = organisation?.role?.permissions
  const canReadConnections =
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentConnections', 'read')
  const canReadAssets = canReadConnections
  const canReadCredentials =
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'IntegrationCredentials', 'read')
  const canReadLogs =
    !!organisationPermissions && userHasPermission(organisationPermissions, 'Logs', 'read')
  const canManageConnectionHosts =
    canReadConnections && userHasPermission(organisationPermissions, 'AgentConnections', 'update')
  const canReadTokens =
    !!organisationPermissions && userHasPermission(organisationPermissions, 'AgentTokens', 'read')
  const canReadRequests =
    !!organisationPermissions && userHasPermission(organisationPermissions, 'AgentRequests', 'read')
  const { data, loading, error, refetch } = useQuery(GetAgentDetail, {
    variables: {
      organisationId: organisation?.id,
      agentId: params.agent,
      includeRequests: canReadRequests,
    },
    skip: !organisation?.id,
    fetchPolicy: 'cache-and-network',
    pollInterval: 15000,
    skipPollAttempt: () => document.hidden,
  })
  const { data: assetsData } = useQuery(GetAgentAssets, {
    variables: {
      organisationId: organisation?.id,
      includeConnections: canReadAssets,
      includeServiceTemplates: canManageConnectionHosts,
    },
    skip: !organisation?.id || (!canReadAssets && !canManageConnectionHosts),
    fetchPolicy: 'cache-and-network',
  })
  const agent = data?.agents?.[0]
  const workflows: AgentDetailWorkflow[] = sortAgentWorkflows(
    (data?.agentWorkflows || []).filter(Boolean)
  )
  const agentActive = isAgentActive(agent?.status)
  const canUpdate = userHasOrganisationAgentPermission(organisation, 'update')
  const canDelete = userHasOrganisationAgentPermission(organisation, 'delete')
  const canCreateWorkflow =
    canUpdate &&
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentWorkflows', 'create')
  const canUpdateWorkflow =
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentWorkflows', 'update')
  const canAllowHosts = canUpdateWorkflow && canManageConnectionHosts
  const canReadMembers =
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentMemberships', 'read')
  // The Members tab lists owners and admins beside the assigned members.
  const { members: globalAccessMembers } = useAgentGlobalAccessMembers(
    organisation?.id,
    canReadMembers
  )
  const canDeleteWorkflow =
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentWorkflows', 'delete')
  const canMintToken =
    !!agent &&
    agentActive &&
    workflows.length > 0 &&
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentTokens', 'create')
  const canRevokeToken =
    !!agent &&
    !!organisationPermissions &&
    userHasPermission(organisationPermissions, 'AgentTokens', 'delete')
  const connections = (assetsData?.agentConnections || []).filter(Boolean)
  const hostRulesModeByService = new Map<string, string | null | undefined>(
    (assetsData?.agentServiceTemplates || [])
      .filter(Boolean)
      .map((service: { serviceType: string; hostRulesMode?: string | null } | null) => [
        service!.serviceType.toLowerCase(),
        service!.hostRulesMode,
      ])
  )
  const pendingRequests: MeshRequestChip[] = (data?.agentRequests || [])
    .filter(Boolean)
    .map(meshRequestChip)
    .sort(byRequestDeadline)

  // Organisation context resolves before the not-found state so a slow
  // session never flashes "Agent not found".
  if (!organisation || (loading && !data)) return <AgentDetailSkeleton />
  // A failed poll keeps the last data on screen.
  if (error && !data) return <AgentError message={error.message} retry={() => refetch()} />
  if (!agent)
    return (
      <AgentEmpty
        title="Agent not found"
        subtitle="This Agent does not exist or has not been assigned to you."
      />
    )

  const harness = agentHarnessMeta(agent.harnessType)
  const HarnessIcon = harness.Icon

  const mintToken = canMintToken ? (
    <MintAgentTokenDialog
      agentId={agent.id}
      workflows={workflows.map(({ id, name }) => ({ id, name }))}
      harnessType={agent.harnessType}
      triggerVariant="primary"
    />
  ) : null

  const counts: Record<string, { count?: number | string; pending?: number }> = {
    Workflows: { count: workflows.length, pending: pendingRequests.length },
    // The log shows its own live state, so the tab needs no count.
    Tokens: { count: agent.tokens.length },
    Members: {
      count: canReadMembers ? agent.memberships.length + globalAccessMembers.length : '—',
    },
  }

  const detail: AgentDetail = {
    team: params.team,
    organisationId: organisation.id,
    agent,
    workflows,
    pendingRequests,
    connections,
    hostRulesModeByService,
    globalAccessMembers,
    agentActive,
    now: Date.now(),
    permissions: {
      canReadAssets,
      canReadCredentials,
      canReadLogs,
      canManageConnectionHosts,
      canReadTokens,
      canReadMembers,
      canUpdate,
      canDelete,
      canCreateWorkflow,
      canUpdateWorkflow,
      canDeleteWorkflow,
      canAllowHosts,
      canRevokeToken,
    },
  }

  return (
    <AgentDetailContext.Provider value={detail}>
      <div className="space-y-5">
        <Link
          href={agentsPath(params.team, 'all')}
          className="inline-flex items-center gap-2 text-sm text-neutral-500 transition ease hover:text-zinc-800 dark:hover:text-zinc-200"
        >
          <FaChevronLeft /> Back to Agents
        </Link>
        <div className="flex min-w-0 items-center gap-4">
          <span className="grid size-20 shrink-0 place-items-center rounded-2xl border border-neutral-500/20 bg-neutral-500/5">
            <HarnessIcon
              role="img"
              aria-label={`${harness.label} harness`}
              className={`size-10 ${harness.iconClass}`}
            />
          </span>
          <div className="min-w-0 flex-1 space-y-1">
            <h2 className="truncate text-lg font-semibold">{agent.name}</h2>
            <div className="flex flex-wrap items-center gap-2">
              {/* Offsets the ghost button's padding so the ID lines up with the name. */}
              <div className="-ml-3">
                <CopyButton
                  value={agent.id}
                  buttonVariant="ghost"
                  title="Copy Agent ID to clipboard"
                >
                  <span className="font-mono text-xs text-neutral-500">{agent.id}</span>
                </CopyButton>
              </div>
              <AgentBadge tone={agentActive ? 'green' : 'red'}>
                {humanizeAgentValue(agent.status)}
              </AgentBadge>
              <AgentBadge>{harness.label}</AgentBadge>
            </div>
          </div>
        </div>

        {/* One block, so the page sits as close under the tabs as a panel did. */}
        <div>
          {/* Each tab is a page of its own, linked like an App's tabs. */}
          <Tab.Group selectedIndex={selectedTab} onChange={setSelectedTab}>
            {/* On phones Generate token wraps under the tabs, so they keep the full width. */}
            <div className="flex flex-wrap items-end sm:flex-nowrap">
              {/* overflow-x-auto lives on the wrapper so the tabs' -mb-px underline isn't clipped */}
              <div className="min-w-0 basis-full overflow-x-auto sm:flex-1 sm:basis-auto">
                <Tab.List className="flex gap-2 w-full min-w-max border-b border-neutral-500/20">
                  {AGENT_TABS.map((tab) => (
                    <Tab as={Fragment} key={tab.name}>
                      {({ selected }) => (
                        <Link
                          href={agentPath(params.team, agent.id, tab.segment)}
                          className={clsx(
                            'p-2 text-xs font-medium whitespace-nowrap border-b -mb-px focus:outline-none transition ease',
                            selected
                              ? 'border-emerald-500 font-semibold text-zinc-900 dark:text-zinc-100'
                              : 'border-transparent text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-100'
                          )}
                        >
                          {tab.name}
                          {counts[tab.name]?.count !== undefined && (
                            <>
                              {' '}
                              <span className="ml-1 text-2xs text-neutral-500">
                                {counts[tab.name].count}
                              </span>
                            </>
                          )}
                          {!!counts[tab.name]?.pending && (
                            <span className="ml-1.5 rounded-full bg-amber-500/15 px-1.5 py-px text-2xs font-semibold text-amber-700 dark:text-amber-400">
                              {counts[tab.name].pending} pending
                            </span>
                          )}
                        </Link>
                      )}
                    </Tab>
                  ))}
                </Tab.List>
              </div>
              {/* The page's one token action, on every tab; beside the tabs, its border continues their rule. */}
              {mintToken && (
                <div className="ml-auto shrink-0 pt-2 sm:border-b sm:border-neutral-500/20 sm:pb-1.5 sm:pl-3 sm:pt-0">
                  {mintToken}
                </div>
              )}
            </div>
          </Tab.Group>
          {/* Under the tabs on phones, Generate token takes some of the page's top space. */}
          <div className={mintToken ? 'pt-3 sm:pt-4' : 'pt-4'}>{props.children}</div>
        </div>
      </div>
    </AgentDetailContext.Provider>
  )
}
