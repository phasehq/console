'use client'

import { createContext, useContext } from 'react'
import type { MeshRequestChip } from '@/components/agents/AgentMeshUtils'

export type AgentDetailWorkflow = {
  id: string
  name: string
  createdAt?: string | null
  contextMarkdown?: string | null
  contextUpdatedAt?: string | null
  contextUpdatedBy?: { id: string; fullName?: string | null; email?: string | null } | null
  expiredConnections?: unknown
  grants: Array<{
    id: string
    expiresAt?: string | null
    temporaryAllows?: unknown
    /** App Connections only: the app (null once deleted, or when the viewer cannot access
     * it) and the environments covered that the viewer can access. */
    app?: { id: string; name: string } | null
    environments?: Array<{ id: string; name: string }> | null
    appRestricted?: boolean | null
    hiddenEnvironmentCount?: number | null
    connection: {
      id: string
      name: string
      serviceType: string
      state: string
      hostRulesVersion: string
      authentication?: {
        id: string
        name: string
        provider?: { id: string; name: string } | null
      } | null
    }
  } | null>
}

export type AgentDetailGrant = NonNullable<AgentDetailWorkflow['grants'][number]>

/** An owner or admin, who reaches every Workflow through their role. */
export type AgentDetailGlobalMember = {
  id: string
  email?: string | null
  fullName?: string | null
  avatarUrl?: string | null
  role?: { name?: string | null } | null
}

/** What an Agent's layout loads once, for every tab of the Agent to read. */
export type AgentDetail = {
  team: string
  organisationId: string
  /** The Agent, as GetAgentDetail returns it. */
  agent: any
  workflows: AgentDetailWorkflow[]
  pendingRequests: MeshRequestChip[]
  /** The organisation's Connections and service templates, for those who may read them. */
  connections: any[]
  hostRulesModeByService: Map<string, string | null | undefined>
  globalAccessMembers: AgentDetailGlobalMember[]
  agentActive: boolean
  now: number
  permissions: {
    canReadAssets: boolean
    canReadCredentials: boolean
    canReadLogs: boolean
    canManageConnectionHosts: boolean
    canReadTokens: boolean
    canReadMembers: boolean
    canUpdate: boolean
    canDelete: boolean
    canCreateWorkflow: boolean
    canUpdateWorkflow: boolean
    canDeleteWorkflow: boolean
    canAllowHosts: boolean
    canRevokeToken: boolean
  }
}

export const AgentDetailContext = createContext<AgentDetail | null>(null)

/** The Agent the surrounding layout loaded. */
export function useAgentDetail(): AgentDetail {
  const detail = useContext(AgentDetailContext)
  if (!detail) throw new Error('An Agent page must be rendered inside the Agent layout')
  return detail
}
