'use client'

import { useMutation } from '@apollo/client'
import { useRouter } from 'next/navigation'
import { toast } from 'react-toastify'
import { UpdateAgentOp } from '@/graphql/mutations/agents/manageAgents.gql'
import { toastUnhandledError } from '@/utils/errors'
import { agentsPath } from '@/utils/agents/routes'
import { AgentSettings } from '@/components/agents/AgentSettings'
import { useAgentDetail } from '@/components/agents/AgentDetailContext'

/** The Agent's details, how its credentials are kept, and the switches that stop it. */
export default function AgentSettingsPage() {
  const router = useRouter()
  const {
    team,
    agent,
    agentActive,
    permissions: { canUpdate, canDelete },
  } = useAgentDetail()
  const [updateAgent, { loading: updating }] = useMutation(UpdateAgentOp)

  const toggleStatus = async () => {
    try {
      await updateAgent({
        variables: { agentId: agent.id, status: agentActive ? 'disabled' : 'active' },
        refetchQueries: ['GetAgentDetail', 'GetAgents'],
        awaitRefetchQueries: true,
      })
      toast.success(agentActive ? 'Agent disabled' : 'Agent enabled')
    } catch (mutationError) {
      toastUnhandledError(mutationError, 'The operation failed')
    }
  }

  return (
    <AgentSettings
      agent={agent}
      active={agentActive}
      canUpdate={canUpdate}
      canDelete={canDelete}
      updating={updating}
      onToggleStatus={toggleStatus}
      onDeleted={() => router.replace(agentsPath(team, 'all'))}
    />
  )
}
