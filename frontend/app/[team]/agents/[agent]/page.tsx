'use client'

import { useRouter } from 'next/navigation'
import { AgentOverview } from '@/components/agents/AgentOverview'
import { useAgentDetail } from '@/components/agents/AgentDetailContext'
import { agentPath, type AgentPageSegment } from '@/utils/agents/routes'

/** The Agent's home: what waits on a decision, then each tab's essentials. */
export default function AgentOverviewPage() {
  const router = useRouter()
  const {
    team,
    organisationId,
    agent,
    workflows,
    pendingRequests,
    globalAccessMembers,
    now,
    permissions: { canReadTokens, canReadMembers },
  } = useAgentDetail()

  return (
    <div className="space-y-6">
      <AgentOverview
        organisationId={organisationId}
        agentId={agent.id}
        team={team}
        workflows={workflows}
        tokens={agent.tokens}
        pendingRequests={pendingRequests}
        canReadTokens={canReadTokens}
        canReadMembers={canReadMembers}
        globalAccessMembers={canReadMembers ? globalAccessMembers : []}
        seen={!!agent.lastSeenAt}
        now={now}
        onOpenTab={(tab) =>
          router.push(agentPath(team, agent.id, tab.toLowerCase() as AgentPageSegment))
        }
      />
    </div>
  )
}
