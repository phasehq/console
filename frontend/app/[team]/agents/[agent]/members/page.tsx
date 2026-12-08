'use client'

import { AgentMembers } from '@/components/agents/AgentMembers'
import { useAgentDetail } from '@/components/agents/AgentDetailContext'

/** Who may use the Agent's Workflows. */
export default function AgentMembersPage() {
  const {
    organisationId,
    agent,
    workflows,
    permissions: { canReadMembers },
  } = useAgentDetail()

  return (
    <AgentMembers
      organisationId={organisationId}
      agentId={agent.id}
      workflows={workflows.map(({ id, name }) => ({ id, name }))}
      canReadMembers={canReadMembers}
      canManageMembers={agent.canManageMembers}
    />
  )
}
