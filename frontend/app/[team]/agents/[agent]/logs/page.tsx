'use client'

import { AgentEventLog } from '@/components/agents/AgentEventLog'
import { agentConnectionTakesHostOverride } from '@/components/agents/AgentEventLogUtils'
import {
  agentHostReviewPending,
  type AgentHostRulesMode,
} from '@/components/agents/AgentConnectionHostRules'
import { useAgentDetail } from '@/components/agents/AgentDetailContext'

/** The Agent's activity log. */
export default function AgentLogsPage() {
  const {
    team,
    organisationId,
    agent,
    workflows,
    connections,
    hostRulesModeByService,
    permissions: { canReadLogs, canAllowHosts },
  } = useAgentDetail()
  // The backend refuses another host while a Connection's custom hosts await review.
  const hostReviewPendingIds = new Set<string>(
    connections
      .filter((connection: any) =>
        agentHostReviewPending(
          hostRulesModeByService.get(connection.serviceType.toLowerCase()) as
            | AgentHostRulesMode
            | undefined,
          connection
        )
      )
      .map((connection: any) => connection.id)
  )

  return (
    <AgentEventLog
      team={team}
      organisationId={organisationId}
      agentId={agent.id}
      workflows={workflows.map(({ id, name, grants }) => ({
        id,
        name,
        connections: grants
          .flatMap((grant) => (grant ? [grant] : []))
          .filter(({ connection }) =>
            agentConnectionTakesHostOverride(connection.serviceType, hostRulesModeByService)
          )
          .map(({ connection }) => ({
            id: connection.id,
            name: connection.name,
            hostRulesVersion: connection.hostRulesVersion,
            requiresHostReview: true,
            hostReviewPending: hostReviewPendingIds.has(connection.id),
          })),
      }))}
      canRead={canReadLogs}
      canAllowHosts={canAllowHosts}
    />
  )
}
