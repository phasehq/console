'use client'

import { useMutation } from '@apollo/client'
import clsx from 'clsx'
import { FaTimes } from 'react-icons/fa'
import { toast } from 'react-toastify'
import { RevokeAgentTokenOp } from '@/graphql/mutations/agents/manageAgents.gql'
import { Alert } from '@/components/common/Alert'
import { ConfirmAgentAction } from '@/components/agents/AgentDialogs'
import {
  AgentAccessDenied,
  AgentEmpty,
  AgentTime,
  agentCardSurface,
  agentRowActions,
} from '@/components/agents/AgentUI'
import { useAgentDetail } from '@/components/agents/AgentDetailContext'

/** The Agent's tokens: one CLI login each, into one Workflow. */
export default function AgentTokensPage() {
  const {
    agent,
    permissions: { canReadTokens, canRevokeToken },
  } = useAgentDetail()
  const [revokeToken] = useMutation(RevokeAgentTokenOp)

  return (
    <div className="space-y-4">
      {canReadTokens && agent.tokens.length > 0 && (
        <p className="text-xs text-neutral-500">Each token logs the Phase CLI into one Workflow.</p>
      )}
      {!canReadTokens ? (
        <AgentAccessDenied subtitle="You do not have permission to view Agent token metadata." />
      ) : agent.tokens.length === 0 ? (
        <AgentEmpty
          title="No Agent tokens"
          subtitle="Generate a scoped Agent token for an agent-only CLI login."
        />
      ) : (
        <div className={clsx(agentCardSurface(), 'overflow-x-auto px-4')}>
          <table className="table-auto min-w-full divide-y divide-zinc-500/40 text-sm">
            <thead>
              <tr>
                <th className="py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Token
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Workflow
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Created
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Last used
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Expires
                </th>
                <th className="px-6 py-3">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-500/20">
              {agent.tokens.map((token: any) => (
                <tr key={token.id} className="group">
                  <td className="py-1.5">
                    <div className="font-medium leading-tight">{token.name}</div>
                    <div className="mt-1 font-mono text-2xs leading-4 text-neutral-500">
                      {token.id}
                    </div>
                  </td>
                  <td className="px-6 py-1.5">{token.workflow.name}</td>
                  <td className="px-6 py-1.5 whitespace-nowrap text-neutral-500">
                    <AgentTime value={token.createdAt} />
                  </td>
                  <td className="px-6 py-1.5 whitespace-nowrap text-neutral-500">
                    <AgentTime value={token.lastUsedAt} />
                  </td>
                  <td className="px-6 py-1.5 whitespace-nowrap text-neutral-500">
                    <AgentTime value={token.expiresAt} />
                  </td>
                  <td className="px-6 py-1.5 text-right">
                    {canRevokeToken && (
                      // On row hover, like token rows on service accounts and members.
                      <div className={clsx('flex justify-end', agentRowActions.row)}>
                        <ConfirmAgentAction
                          title="Revoke Agent token"
                          description="The token will stop working immediately, wherever it is in use."
                          actionLabel="Revoke"
                          triggerVariant="danger"
                          triggerProps={{ icon: FaTimes }}
                          onConfirm={async () => {
                            await revokeToken({
                              variables: { tokenId: token.id },
                              refetchQueries: ['GetAgentDetail'],
                              awaitRefetchQueries: true,
                            })
                            toast.success('Agent token revoked')
                          }}
                        />
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Alert variant="info" icon size="sm">
        <span className="text-xs">
          Agent tokens are endpoint scoped. Token values are revealed once and never available from
          this page.
        </span>
      </Alert>
    </div>
  )
}
