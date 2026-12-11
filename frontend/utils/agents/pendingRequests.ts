'use client'

import { useContext, useEffect, useMemo } from 'react'
import { useQuery } from '@apollo/client'
import { organisationContext } from '@/contexts/organisationContext'
import { userHasPermission } from '@/utils/access/permissions'
import { GetPendingAgentRequestCount } from '@/graphql/queries/agents/getPendingAgentRequestCount.gql'

// Only a visible tab polls, as every query does; a hidden one catches up when it is shown.
const PENDING_REQUEST_POLL_MS = 60_000

// Under /assets so it loads without a session check, like /favicon.svg.
const ATTENTION_FAVICON = '/assets/images/favicon-attention.svg'

/** Whether the member may open the Requests section at all. */
export function useCanReadAgentRequests() {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const permissions = organisation?.role?.permissions
  return !!permissions && userHasPermission(permissions, 'AgentRequests', 'read')
}

/**
 * How many pending requests wait on this member: the ones they may resolve.
 * Only the page title polls; other callers read the cache.
 */
export function usePendingAgentRequestCount({ poll = false }: { poll?: boolean } = {}) {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const canRead = useCanReadAgentRequests()
  const skip = !organisation?.id || !canRead
  const { data, refetch } = useQuery(GetPendingAgentRequestCount, {
    variables: { organisationId: organisation?.id },
    skip,
    fetchPolicy: poll ? 'cache-and-network' : 'cache-only',
    pollInterval: poll ? PENDING_REQUEST_POLL_MS : undefined,
  })
  useEffect(() => {
    if (!poll || skip) return
    const catchUp = () => {
      if (!document.hidden) refetch().catch(() => undefined)
    }
    document.addEventListener('visibilitychange', catchUp)
    return () => document.removeEventListener('visibilitychange', catchUp)
  }, [poll, skip, refetch])
  const count = data?.agentRequestQueue?.pendingCount
  return canRead && typeof count === 'number' && count > 0 ? count : 0
}

export type PendingAgentRequest = { id: string; title: string; kind: string; agentName: string }

/**
 * The newest pending requests that wait on this member, at most five: the count's own query
 * holds them, so this reads the cache and makes no request of its own.
 */
export function usePendingAgentRequests(): PendingAgentRequest[] {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const canRead = useCanReadAgentRequests()
  const { data } = useQuery(GetPendingAgentRequestCount, {
    variables: { organisationId: organisation?.id },
    skip: !organisation?.id || !canRead,
    fetchPolicy: 'cache-only',
  })
  const requests = data?.agentRequestQueue?.requests
  return useMemo(
    () =>
      canRead
        ? (requests ?? [])
            .filter(Boolean)
            .map(
              (request: {
                id: string
                title?: string | null
                kind?: string | null
                agent?: { name?: string | null } | null
              }) => ({
                id: request.id,
                title: request.title ?? '',
                kind: request.kind ?? '',
                agentName: request.agent?.name ?? '',
              })
            )
        : [],
    [canRead, requests]
  )
}

/** "(2) Apps · acme | Phase Console" while requests are pending. */
export const withPendingRequestCount = (title: string, count: number) =>
  count > 0 ? `(${count}) ${title}` : title

export function usePendingRequestFavicon(pending: boolean) {
  useEffect(() => {
    if (!pending) return
    const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"][type="image/svg+xml"]')
    const original = icon?.getAttribute('href')
    if (!icon || !original) return
    icon.setAttribute('href', ATTENTION_FAVICON)
    return () => icon.setAttribute('href', original)
  }, [pending])
}
