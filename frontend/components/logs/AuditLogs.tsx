'use client'

import { GetAuditLogs } from '@/graphql/queries/organisation/getAuditLogs.gql'
import { GetOrganisationMembers } from '@/graphql/queries/organisation/getOrganisationMembers.gql'
import { GetServiceAccounts } from '@/graphql/queries/service-accounts/getServiceAccounts.gql'
import { NetworkStatus, useQuery } from '@apollo/client'
import {
  ApiAuditEventActorTypeChoices,
  ApiAuditEventResourceTypeChoices,
  AuditEventType,
  OrganisationMemberType,
  ServiceAccountType,
} from '@/apollo/graphql'
import { Disclosure, Menu, Transition } from '@headlessui/react'
import clsx from 'clsx'
import {
  FaChevronRight,
  FaChevronDown,
  FaCircle,
  FaCheckCircle,
  FaBan,
  FaUser,
  FaUserSlash,
  FaRobot,
  FaArrowRight,
} from 'react-icons/fa'
import { FiRefreshCw, FiChevronsDown } from 'react-icons/fi'
import { FaArrowRotateLeft, FaFilter } from 'react-icons/fa6'
import { relativeTimeFromDates } from '@/utils/time'
import { Fragment, useContext, useState, useEffect, useRef } from 'react'
import { Button } from '@/components/common/Button'
import { Count } from 'reaviz'
import { organisationContext } from '@/contexts/organisationContext'
import { userHasGlobalAccess, userHasPermission } from '@/utils/access/permissions'
import { useResponsiveColSpan } from '@/hooks/useResponsiveColSpan'
import { EmptyState } from '../common/EmptyState'
import { Combobox, RadioGroup } from '@headlessui/react'
import { Avatar } from '../common/Avatar'
import Link from 'next/link'
import { appSecretsUrl } from '@/utils/appLinks'

const LOGS_START_DATE = 1682904457000
const DAY = 24 * 60 * 60 * 1000
const getCurrentTimeStamp = () => Date.now()
const DEFAULT_PAGE_SIZE = 50
const COUNT_ACCURACY_THRESHOLD = 10000

type ResourceTab = {
  key: string
  label: string
  resourceType: string | null
}

const RESOURCE_TABS: ResourceTab[] = [
  { key: 'all', label: 'All', resourceType: null },
  { key: 'app', label: 'Apps', resourceType: 'app' },
  { key: 'env', label: 'Environments', resourceType: 'env' },
  { key: 'role', label: 'Roles', resourceType: 'role' },
  { key: 'sa', label: 'Service Accounts', resourceType: 'sa' },
  { key: 'member', label: 'Members', resourceType: 'member' },
  { key: 'team', label: 'Teams', resourceType: 'team' },
  { key: 'invite', label: 'Invites', resourceType: 'invite' },
  { key: 'policy', label: 'Network Policies', resourceType: 'policy' },
  { key: 'rs', label: 'Rotating Secrets', resourceType: 'rs' },
  { key: 'stream', label: 'Log Streams', resourceType: 'stream' },
  { key: 'tokens', label: 'Tokens', resourceType: null },
]

// Filter values match the raw DB strings (same convention as the
// `resourceType` on each RESOURCE_TABS entry). The auto-generated
// `ApiAuditEventResourceTypeChoices` enum maps these to upper-case
// names on the response side, but the server-side filter compares
// against `AuditEvent.resource_type` directly, which is lowercase.
const TOKEN_RESOURCE_TYPES: string[] = ['pat', 'sa_token', 'svc_token']

const getEventTypeColor = (eventType: string) => {
  if (eventType === 'C') return 'bg-emerald-500'
  if (eventType === 'U') return 'bg-yellow-500'
  if (eventType === 'R') return 'bg-blue-500'
  if (eventType === 'D') return 'bg-red-500'
  if (eventType === 'A') return 'bg-purple-500'
  return 'bg-neutral-500'
}

const getEventTypeText = (eventType: string) => {
  if (eventType === 'C') return 'Create'
  if (eventType === 'U') return 'Update'
  if (eventType === 'R') return 'Read'
  if (eventType === 'D') return 'Delete'
  if (eventType === 'A') return 'Access'
  return eventType
}

const getResourceTypeLabel = (resourceType: string) => {
  const labels: Record<string, string> = {
    [ApiAuditEventResourceTypeChoices.App]: 'App',
    [ApiAuditEventResourceTypeChoices.Env]: 'Environment',
    [ApiAuditEventResourceTypeChoices.Role]: 'Role',
    [ApiAuditEventResourceTypeChoices.Sa]: 'Service Account',
    [ApiAuditEventResourceTypeChoices.Member]: 'Member',
    [ApiAuditEventResourceTypeChoices.Team]: 'Team',
    [ApiAuditEventResourceTypeChoices.Policy]: 'Network Policy',
    [ApiAuditEventResourceTypeChoices.Pat]: 'Personal Access Token',
    [ApiAuditEventResourceTypeChoices.SaToken]: 'Service Account Token',
    [ApiAuditEventResourceTypeChoices.SvcToken]: 'Service Token',
    [ApiAuditEventResourceTypeChoices.Invite]: 'Invite',
    [ApiAuditEventResourceTypeChoices.Rs]: 'Rotating Secret',
    [ApiAuditEventResourceTypeChoices.Stream]: 'Log Stream',
    [ApiAuditEventResourceTypeChoices.Org]: 'Organisation',
  }
  return labels[resourceType] || resourceType
}

const parseJsonField = (val: any): Record<string, any> | null => {
  if (!val) return null
  if (typeof val === 'object') return val
  try {
    return JSON.parse(val)
  } catch {
    return null
  }
}

/** Build a link to the resource if possible */
const getResourceLink = (
  log: AuditEventType,
  resourceMeta: Record<string, any> | null,
  team: string
): string | null => {
  // Don't link to deleted resources
  if (log.eventType === 'D') return null

  const rt = log.resourceType
  const id = log.resourceId

  if (rt === ApiAuditEventResourceTypeChoices.App) return `/${team}/apps/${id}`
  if (rt === ApiAuditEventResourceTypeChoices.Env && resourceMeta?.app_id)
    return appSecretsUrl(team, resourceMeta.app_id, { envId: id })
  if (rt === ApiAuditEventResourceTypeChoices.Role) return `/${team}/access/roles`
  if (rt === ApiAuditEventResourceTypeChoices.Org) return `/${team}/settings?tab=organisation`
  if (rt === ApiAuditEventResourceTypeChoices.Sa) return `/${team}/access/service-accounts/${id}`
  if (rt === ApiAuditEventResourceTypeChoices.Member) return `/${team}/access/members/${id}`
  if (rt === ApiAuditEventResourceTypeChoices.Team) return `/${team}/access/teams/${id}`
  if (rt === ApiAuditEventResourceTypeChoices.Policy) return `/${team}/access/network`
  if (rt === ApiAuditEventResourceTypeChoices.Pat) return `/${team}/access/authentication`
  if (rt === ApiAuditEventResourceTypeChoices.SaToken && resourceMeta?.service_account_id)
    return `/${team}/access/service-accounts/${resourceMeta.service_account_id}`
  if (rt === ApiAuditEventResourceTypeChoices.SvcToken && resourceMeta?.app_id)
    return `/${team}/apps/${resourceMeta.app_id}`
  if (
    rt === ApiAuditEventResourceTypeChoices.Rs &&
    resourceMeta?.app_id &&
    resourceMeta?.environment_id
  )
    return appSecretsUrl(team, resourceMeta.app_id, { envId: resourceMeta.environment_id })
  if (rt === ApiAuditEventResourceTypeChoices.Stream)
    return `/${team}/integrations/log-streams`

  return null
}

const LogRow = ({
  log,
  members,
  serviceAccounts,
  team,
  colSpan,
}: {
  log: AuditEventType
  members: OrganisationMemberType[]
  serviceAccounts: ServiceAccountType[]
  team: string
  colSpan: number
}) => {
  const actorMeta = parseJsonField(log.actorMetadata)
  const resourceMeta = parseJsonField(log.resourceMetadata)
  const oldValues = parseJsonField(log.oldValues)
  const newValues = parseJsonField(log.newValues)

  // Resolve actor display. actorDeleted is server-computed from actor_id:
  // don't fall through to the metadata email — a freed address can be
  // re-registered, and the email/username matchers below would then pin
  // the deleted user's events on the new account.
  const actorDeleted = !!log.actorDeleted
  const member = actorDeleted
    ? undefined
    : members.find(
        (m) =>
          m.id === log.actorId ||
          m.email === actorMeta?.email ||
          (actorMeta?.username && m.fullName === actorMeta?.username)
      )
  const isSaActor = log.actorType === ApiAuditEventActorTypeChoices.Sa
  const sa = isSaActor ? serviceAccounts.find((s) => s.id === log.actorId) : null

  const actorDisplayName = actorDeleted
    ? 'Deleted account'
    : member
      ? member.fullName || member.email || 'User'
      : sa
        ? sa.name
        : isSaActor
          ? actorMeta?.name || 'Service Account'
          : actorMeta?.email || actorMeta?.username || 'User'

  // First word only for the narrow mobile actor column
  const actorShortName = actorDisplayName?.split(' ')[0] || actorDisplayName

  // Token attribution. Populated when the request came via a PAT or
  // service-account token (REST/CLI). Absent for session-driven console
  // and GraphQL traffic — we surface that as a browser icon instead.
  const actorToken = (actorMeta?.token as { name?: string; type?: string } | undefined) ?? null

  // Build a link to the actor's profile / detail page so operators can
  // pivot from a log entry directly to "who/what is this?".
  const actorLink = actorDeleted
    ? null
    : isSaActor
      ? `/${team}/access/service-accounts/${log.actorId}`
      : log.actorId
        ? `/${team}/access/members/${log.actorId}`
        : null

  // Tokens live on the account's detail page (SA detail lists its tokens;
  // members' PAT page is per-user — link to the member for cross-user
  // attribution, otherwise to the dedicated /authentication PAT manager).
  const tokenLink =
    actorToken && actorToken.type === 'sa_token'
      ? `/${team}/access/service-accounts/${log.actorId}`
      : actorToken && actorToken.type === 'user_token' && !actorDeleted
        ? `/${team}/access/members/${log.actorId}`
        : null

  const ActorAvatar = ({ size = 'sm' }: { size?: 'sm' | 'md' }) =>
    actorDeleted ? (
      <FaUserSlash className="text-neutral-500" />
    ) : member ? (
      <Avatar member={member} size={size} />
    ) : sa ? (
      <Avatar serviceAccount={sa} size={size} />
    ) : isSaActor ? (
      <FaRobot className="text-neutral-500" />
    ) : (
      <FaUser className="text-neutral-500" />
    )

  const relativeTimeStamp = relativeTimeFromDates(new Date(log.timestamp))
  const verboseTimeStamp = new Date(log.timestamp).toISOString()

  const resourceLink = getResourceLink(log, resourceMeta, team)

  // Resolve resource to a member or SA entity when applicable
  const resourceMember =
    log.resourceType === ApiAuditEventResourceTypeChoices.Member
      ? members.find((m) => m.id === log.resourceId)
      : null
  const resourceSa =
    log.resourceType === ApiAuditEventResourceTypeChoices.Sa
      ? serviceAccounts.find((s) => s.id === log.resourceId)
      : null

  const resourceDisplayLabel = resourceMember
    ? resourceMember.fullName || resourceMember.email || 'Member'
    : resourceSa
      ? resourceSa.name || 'Service Account'
      : getResourceTypeLabel(log.resourceType)

  const LogField = ({ label, children }: { label: string; children: React.ReactNode }) => (
    <div className="space-y-0.5">
      <div className="text-2xs font-medium uppercase tracking-wider text-neutral-500">{label}</div>
      <div className="text-2xs md:text-xs font-medium font-mono">{children}</div>
    </div>
  )

  /** Resolve a UUID to a member or service account display chip */
  const resolveAccountId = (id: string) => {
    const m = members.find((m) => m.id === id)
    if (m)
      return (
        <span className="inline-flex items-center gap-1">
          <Avatar member={m} size="sm" />
          <span>{m.fullName || m.email}</span>
        </span>
      )
    const s = serviceAccounts.find((s) => s.id === id)
    if (s)
      return (
        <span className="inline-flex items-center gap-1">
          <Avatar serviceAccount={s} size="sm" />
          <span>{s.name}</span>
        </span>
      )
    return <span className="font-mono">{id}</span>
  }

  /** Check if an array contains string account IDs */
  const isAccountIdList = (key: string, val: any): boolean => {
    if (!Array.isArray(val) || val.length === 0) return false
    // Must be an array of strings (not objects)
    if (!val.every((v: any) => typeof v === 'string')) return false
    const accountKeys = ['members_added', 'members_removed']
    if (accountKeys.includes(key)) return true
    // Heuristic: array of UUID-like strings
    return val.every((v: any) => v.length >= 32 && v.includes('-'))
  }

  /** Check if an array contains member detail objects (from bulk add) */
  const isMemberDetailList = (val: any): boolean => {
    if (!Array.isArray(val) || val.length === 0) return false
    return val.every((v: any) => typeof v === 'object' && v !== null && 'id' in v && 'name' in v)
  }

  const AccountList = ({ ids, variant }: { ids: string[]; variant: 'added' | 'removed' }) => (
    <div
      className={clsx(
        'flex flex-wrap gap-1.5 rounded px-2 py-1 mt-0.5',
        variant === 'removed' ? 'bg-red-500/10' : 'bg-emerald-500/10'
      )}
    >
      {ids.map((id) => (
        <span
          key={id}
          className={clsx(
            'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs',
            variant === 'removed'
              ? 'text-red-600 dark:text-red-400 line-through'
              : 'text-emerald-600 dark:text-emerald-400'
          )}
        >
          {variant === 'removed' ? '- ' : '+ '}
          {resolveAccountId(id)}
        </span>
      ))}
    </div>
  )

  /** Resolve an item to a display chip — tries member/SA lookup, falls back to item.name */
  const resolveItemDisplay = (item: { id: string; name: string }) => {
    const m = members.find((m) => m.id === item.id)
    if (m)
      return (
        <span className="inline-flex items-center gap-1">
          <Avatar member={m} size="sm" />
          <span>{m.fullName || m.email}</span>
        </span>
      )
    const s = serviceAccounts.find((s) => s.id === item.id)
    if (s)
      return (
        <span className="inline-flex items-center gap-1">
          <Avatar serviceAccount={s} size="sm" />
          <span>{s.name}</span>
        </span>
      )
    return <span>{item.name}</span>
  }

  /** Render detail objects with optional env scope (members, SAs, or apps) */
  const MemberDetailList = ({
    items,
    variant,
  }: {
    items: Array<{
      id: string
      name: string
      type?: string
      env_scope?: string[]
      environments?: string[]
    }>
    variant: 'added' | 'removed'
  }) => (
    <div className="space-y-1 mt-0.5">
      {items.map((item) => (
        <div
          key={item.id}
          className={clsx(
            'flex items-center gap-2 rounded px-2 py-1 text-xs',
            variant === 'removed'
              ? 'bg-red-500/10 text-red-600 dark:text-red-400'
              : 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
          )}
        >
          <span
            className={clsx(
              'inline-flex items-center gap-1',
              variant === 'removed' && 'line-through'
            )}
          >
            {variant === 'removed' ? '- ' : '+ '}
            {resolveItemDisplay(item)}
          </span>
          {(item.env_scope || item.environments) &&
            (item.env_scope || item.environments)!.length > 0 && (
              <span className="text-neutral-500 font-normal">
                ({(item.env_scope || item.environments)!.join(', ')})
              </span>
            )}
        </div>
      ))}
    </div>
  )

  const ChangeDiff = ({
    oldVals,
    newVals,
  }: {
    oldVals: Record<string, any> | null
    newVals: Record<string, any> | null
  }) => {
    // Collect only keys where values actually differ
    const allKeys = new Set([...Object.keys(oldVals || {}), ...Object.keys(newVals || {})])

    const humanizeKey = (key: string): string => {
      const labels: Record<string, string> = {
        apps_granted: 'Apps Granted',
        apps_revoked: 'Apps Revoked',
        members_added: 'Members Added',
        members_removed: 'Members Removed',
        envs_added: 'Environments Added',
        envs_removed: 'Environments Removed',
        env_scope: 'Environment Scope',
        access_updated: 'Access Updated',
      }
      return labels[key] || key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
    }

    const changedKeys = Array.from(allKeys).filter((key) => {
      const oldVal = oldVals?.[key]
      const newVal = newVals?.[key]
      return JSON.stringify(oldVal) !== JSON.stringify(newVal)
    })

    if (changedKeys.length === 0) return null

    return (
      <div className="space-y-1">
        {changedKeys.map((key) => {
          const oldVal = oldVals?.[key]
          const newVal = newVals?.[key]

          // Render a single member-detail object (e.g. team owner transfer)
          // as an avatar card rather than raw JSON
          const isMemberDetail = (v: any): boolean =>
            v !== null && typeof v === 'object' && !Array.isArray(v) && 'id' in v && 'name' in v
          if (isMemberDetail(oldVal) || isMemberDetail(newVal)) {
            const renderCard = (
              v: { id: string; name: string },
              variant: 'added' | 'removed'
            ) => (
              <div
                className={clsx(
                  'flex items-center gap-2 rounded px-2 py-1 text-xs mt-0.5',
                  variant === 'removed'
                    ? 'bg-red-500/10 text-red-600 dark:text-red-400'
                    : 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
                )}
              >
                <span
                  className={clsx(
                    'inline-flex items-center gap-1',
                    variant === 'removed' && 'line-through'
                  )}
                >
                  {variant === 'removed' ? '- ' : '+ '}
                  {resolveItemDisplay(v)}
                </span>
              </div>
            )
            return (
              <div key={key} className="text-xs">
                <span className="text-neutral-500 font-medium">{humanizeKey(key)}</span>
                {isMemberDetail(oldVal) && renderCard(oldVal, 'removed')}
                {isMemberDetail(newVal) && renderCard(newVal, 'added')}
              </div>
            )
          }

          // Render member detail objects (from bulk add/remove with env scope)
          if (isMemberDetailList(oldVal) || isMemberDetailList(newVal)) {
            return (
              <div key={key} className="text-xs">
                <span className="text-neutral-500 font-medium">{humanizeKey(key)}</span>
                {oldVal !== undefined && Array.isArray(oldVal) && (
                  <MemberDetailList items={oldVal} variant="removed" />
                )}
                {newVal !== undefined && Array.isArray(newVal) && (
                  <MemberDetailList items={newVal} variant="added" />
                )}
              </div>
            )
          }

          // Render env scope change objects ({app, environments})
          const isEnvScopeList = (v: any) =>
            Array.isArray(v) &&
            v.length > 0 &&
            v.every((x: any) => typeof x === 'object' && 'app' in x && 'environments' in x)
          if (isEnvScopeList(oldVal) || isEnvScopeList(newVal)) {
            const renderEnvScopes = (
              items: Array<{ app: string; environments: string[] }>,
              variant: 'added' | 'removed'
            ) => (
              <div className="space-y-1 mt-0.5">
                {items.map((item) => (
                  <div
                    key={item.app}
                    className={clsx(
                      'flex items-center gap-2 rounded px-2 py-1 text-xs',
                      variant === 'removed'
                        ? 'bg-red-500/10 text-red-600 dark:text-red-400'
                        : 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
                    )}
                  >
                    <span className={clsx(variant === 'removed' && 'line-through')}>
                      {variant === 'removed' ? '- ' : '+ '}
                      {item.app}
                    </span>
                    <span className="text-neutral-500 font-normal">
                      ({item.environments.join(', ')})
                    </span>
                  </div>
                ))}
              </div>
            )
            return (
              <div key={key} className="text-xs">
                <span className="text-neutral-500 font-medium">{humanizeKey(key)}</span>
                {oldVal !== undefined &&
                  Array.isArray(oldVal) &&
                  renderEnvScopes(oldVal, 'removed')}
                {newVal !== undefined && Array.isArray(newVal) && renderEnvScopes(newVal, 'added')}
              </div>
            )
          }

          // Render account ID lists with avatars
          if (isAccountIdList(key, oldVal) || isAccountIdList(key, newVal)) {
            return (
              <div key={key} className="text-xs">
                <span className="text-neutral-500 font-medium">{humanizeKey(key)}</span>
                {oldVal !== undefined && Array.isArray(oldVal) && (
                  <AccountList ids={oldVal} variant="removed" />
                )}
                {newVal !== undefined && Array.isArray(newVal) && (
                  <AccountList ids={newVal} variant="added" />
                )}
              </div>
            )
          }

          const isObj = typeof oldVal === 'object' || typeof newVal === 'object'

          if (isObj) {
            return (
              <div key={key} className="text-xs">
                <span className="text-neutral-500 font-medium">{humanizeKey(key)}</span>
                {oldVal !== undefined && (
                  <pre className="text-red-600 dark:text-red-400 bg-red-500/10 rounded px-2 py-1 mt-0.5 text-xs overflow-auto max-h-32">
                    - {JSON.stringify(oldVal, null, 2)}
                  </pre>
                )}
                {newVal !== undefined && (
                  <pre className="text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 rounded px-2 py-1 mt-0.5 text-xs overflow-auto max-h-32">
                    + {JSON.stringify(newVal, null, 2)}
                  </pre>
                )}
              </div>
            )
          }

          return (
            <div key={key} className="text-xs flex items-center gap-2 flex-wrap">
              <span className="text-neutral-500 font-medium">{humanizeKey(key)}:</span>
              {oldVal !== undefined && (
                <span className="text-red-600 dark:text-red-400 bg-red-500/10 rounded px-1.5 py-0.5 line-through">
                  {String(oldVal)}
                </span>
              )}
              {oldVal !== undefined && newVal !== undefined && (
                <span className="text-neutral-500">&rarr;</span>
              )}
              {newVal !== undefined && (
                <span className="text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 rounded px-1.5 py-0.5">
                  {String(newVal)}
                </span>
              )}
            </div>
          )
        })}
      </div>
    )
  }

  const hasChanges =
    (oldValues || newValues) &&
    Array.from(new Set([...Object.keys(oldValues || {}), ...Object.keys(newValues || {})])).some(
      (key) => JSON.stringify(oldValues?.[key]) !== JSON.stringify(newValues?.[key])
    )

  const isMemberDeletion =
    log.eventType === 'D' && log.resourceType === ApiAuditEventResourceTypeChoices.Member
  const isMemberCreation =
    log.eventType === 'C' && log.resourceType === ApiAuditEventResourceTypeChoices.Member
  const isSaDeletion =
    log.eventType === 'D' && log.resourceType === ApiAuditEventResourceTypeChoices.Sa
  const isSaCreation =
    log.eventType === 'C' && log.resourceType === ApiAuditEventResourceTypeChoices.Sa

  const memberAuditName = isMemberDeletion
    ? log.description?.match(/^Removed member '(.+)' from/)?.[1] ||
      (resourceMeta?.name as string | undefined) ||
      null
    : (resourceMeta?.name as string | undefined) || null
  const memberAuditEmail =
    (resourceMeta?.email as string | undefined) ||
    (oldValues?.email as string | undefined) ||
    (newValues?.email as string | undefined) ||
    null
  const memberAuditRole =
    (newValues?.role as string | undefined) || (oldValues?.role as string | undefined) || null

  const saAuditName =
    (newValues?.name as string | undefined) ||
    (oldValues?.name as string | undefined) ||
    (resourceMeta?.name as string | undefined) ||
    null
  const saAuditRole =
    (newValues?.role as string | undefined) || (oldValues?.role as string | undefined) || null
  const liveSa = serviceAccounts.find((s) => s.id === log.resourceId)
  const saStub = saAuditName
    ? ({ id: log.resourceId, name: saAuditName } as ServiceAccountType)
    : null

  const MemberAuditCard = ({ variant }: { variant: 'created' | 'removed' }) => {
    const isRemoved = variant === 'removed'
    return (
      <div
        className={clsx(
          'flex items-center gap-3 rounded-lg ring-1 px-3 py-2',
          isRemoved ? 'bg-red-500/10 ring-red-500/20' : 'bg-emerald-500/10 ring-emerald-500/20'
        )}
      >
        <div className={clsx(isRemoved && 'opacity-60')}>
          {resourceMember ? (
            <Avatar member={resourceMember} size="md" />
          ) : (
            <Avatar
              user={{ name: memberAuditName, email: memberAuditEmail, image: null }}
              size="md"
              showTitle={false}
            />
          )}
        </div>
        <div className="flex flex-col leading-tight">
          {memberAuditName && (
            <span
              className={clsx(
                'text-sm font-medium',
                isRemoved
                  ? 'text-red-600 dark:text-red-400 line-through'
                  : 'text-emerald-600 dark:text-emerald-400'
              )}
            >
              {memberAuditName}
            </span>
          )}
          {memberAuditEmail && (
            <span
              className={clsx(
                'text-xs',
                isRemoved
                  ? 'text-red-600/70 dark:text-red-400/70 line-through'
                  : 'text-emerald-600/70 dark:text-emerald-400/70'
              )}
            >
              {memberAuditEmail}
            </span>
          )}
          {memberAuditRole && (
            <span className="text-2xs text-neutral-500 mt-0.5">Role: {memberAuditRole}</span>
          )}
        </div>
      </div>
    )
  }

  const ServiceAccountAuditCard = ({ variant }: { variant: 'created' | 'removed' }) => {
    const sa = liveSa || saStub
    const isRemoved = variant === 'removed'
    return (
      <div
        className={clsx(
          'flex items-center gap-3 rounded-lg ring-1 px-3 py-2',
          isRemoved ? 'bg-red-500/10 ring-red-500/20' : 'bg-emerald-500/10 ring-emerald-500/20'
        )}
      >
        <div className={clsx(isRemoved && 'opacity-60')}>
          {sa ? <Avatar serviceAccount={sa} size="md" /> : <FaRobot className="text-neutral-500" />}
        </div>
        <div className="flex flex-col leading-tight">
          {saAuditName && (
            <span
              className={clsx(
                'text-sm font-medium',
                isRemoved
                  ? 'text-red-600 dark:text-red-400 line-through'
                  : 'text-emerald-600 dark:text-emerald-400'
              )}
            >
              {saAuditName}
            </span>
          )}
          <span
            className={clsx(
              'text-xs font-mono',
              isRemoved
                ? 'text-red-600/70 dark:text-red-400/70 line-through'
                : 'text-emerald-600/70 dark:text-emerald-400/70'
            )}
          >
            {log.resourceId}
          </span>
          {saAuditRole && (
            <span className="text-2xs text-neutral-500 mt-0.5">Role: {saAuditRole}</span>
          )}
        </div>
      </div>
    )
  }

  return (
    <Disclosure>
      {({ open }) => (
        <>
          <Disclosure.Button
            as="tr"
            className={clsx(
              'py-4 border-neutral-500/20 transition duration-300 ease-in-out cursor-pointer',
              open
                ? 'bg-neutral-100 dark:bg-neutral-800 border-r'
                : 'border-b hover:bg-neutral-100 dark:hover:bg-neutral-800'
            )}
          >
            <td
              className={clsx(
                'px-1.5 md:px-6 py-2 border-l',
                open ? 'border-l-emerald-500' : 'border-l-transparent'
              )}
            >
              <FaChevronRight
                className={clsx(
                  'transform transition-all duration-300 text-xs',
                  open && 'rotate-90 text-emerald-500'
                )}
              />
            </td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2">
              <div className="text-2xs md:text-xs flex items-center gap-1.5 md:gap-2 min-w-0 text-zinc-900 dark:text-zinc-100 font-medium">
                <span className="shrink-0">
                  <ActorAvatar />
                </span>
                <span className="min-w-0 truncate md:hidden">{actorShortName}</span>
                <span className="min-w-0 truncate hidden md:inline">{actorDisplayName}</span>
              </div>
            </td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2">
              <div className="flex flex-row items-center gap-2 -ml-1 min-w-0">
                <span
                  className={clsx(
                    'h-1.5 w-1.5 rounded-full shrink-0',
                    getEventTypeColor(log.eventType)
                  )}
                />
                <div className="hidden md:block text-zinc-800 dark:text-zinc-200 text-xs font-medium">
                  {getEventTypeText(log.eventType)}
                </div>
                {/* On mobile the description doubles as the event summary; the
                    event/resource type text lives in the expanded view */}
                <div className="md:hidden min-w-0 truncate text-2xs text-zinc-800 dark:text-zinc-200">
                  {log.description || getEventTypeText(log.eventType)}
                </div>
              </div>
            </td>
            <td className="hidden md:table-cell whitespace-nowrap px-6 py-2">
              <span className="text-2xs font-medium">{getResourceTypeLabel(log.resourceType)}</span>
            </td>
            <td className="hidden md:table-cell px-6 py-2 max-w-md truncate text-xs">{log.description}</td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2 text-2xs md:text-xs capitalize">{relativeTimeStamp}</td>
          </Disclosure.Button>
          <Transition
            as="tr"
            enter="transition duration-100 ease-out"
            enterFrom="transform scale-95 opacity-0"
            enterTo="transform scale-100 opacity-100"
            leave="transition duration-75 ease-out"
            leaveFrom="transform scale-100 opacity-100"
            leaveTo="transform scale-95 opacity-0"
          >
            {/* Borders live on the td so they render in the same border-collapse
                model (and on the same grid line) as the collapsed row's cell border */}
            <td
              colSpan={colSpan}
              className={clsx(
                'border-neutral-500/20 border-l',
                open ? 'border-l-emerald-500 border-b border-r' : 'border-l-transparent'
              )}
            >
              <Disclosure.Panel
                className={clsx(
                  'p-4 w-full space-y-4 bg-neutral-100 dark:bg-neutral-800',
                  open && 'shadow-xl'
                )}
              >
                <div className="space-y-4">
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    <LogField label="Actor">
                      <div className="flex items-center gap-1">
                        <ActorAvatar />
                        {actorLink ? (
                          <Link
                            href={actorLink}
                            onClick={(e) => e.stopPropagation()}
                            className="hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline"
                          >
                            {actorDisplayName}
                          </Link>
                        ) : (
                          actorDisplayName
                        )}
                      </div>
                    </LogField>

                    <LogField label="Via">
                      {actorToken ? (
                        tokenLink ? (
                          <Link
                            href={tokenLink}
                            onClick={(e) => e.stopPropagation()}
                            className="hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline"
                          >
                            {actorToken.name}
                          </Link>
                        ) : (
                          <span>{actorToken.name}</span>
                        )
                      ) : (
                        <span className="text-neutral-500">Console</span>
                      )}
                    </LogField>

                    <LogField label="Event">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={clsx(
                            'h-1.5 w-1.5 rounded-full shrink-0',
                            getEventTypeColor(log.eventType)
                          )}
                        />
                        {getEventTypeText(log.eventType)}
                        <span className="text-neutral-500">
                          · {getResourceTypeLabel(log.resourceType)}
                        </span>
                      </div>
                    </LogField>

                    {log.description && (
                      <div className="md:col-span-3">
                        <LogField label="Description">{log.description}</LogField>
                      </div>
                    )}

                    <LogField label="Resource">
                      <div className="flex items-center gap-1">
                        {resourceMember ? (
                          <Avatar member={resourceMember} size="sm" />
                        ) : resourceSa ? (
                          <FaRobot className="text-neutral-500 text-xs" />
                        ) : null}
                        <span>
                          {`${resourceDisplayLabel}${
                            !resourceMember && !resourceSa && resourceMeta?.name
                              ? ` (${resourceMeta.name})`
                              : ''
                          }`}
                        </span>
                        {resourceLink && (
                          <Link href={resourceLink} onClick={(e) => e.stopPropagation()}>
                            <Button variant="outline" classString="text-2xs px-1.5 py-0.5 ml-1">
                              <FaArrowRight />
                            </Button>
                          </Link>
                        )}
                      </div>
                    </LogField>

                    <LogField label="Resource ID">
                      <span className="break-all">{log.resourceId}</span>
                    </LogField>

                    {resourceMeta?.app_name && (
                      <LogField label="App">
                        <div className="flex items-center gap-1">
                          {resourceMeta.app_name}
                          {resourceMeta?.app_id && (
                            <Link
                              href={`/${team}/apps/${resourceMeta.app_id}`}
                              onClick={(e) => e.stopPropagation()}
                            >
                              <Button variant="outline" classString="text-2xs px-1.5 py-0.5 ml-1">
                                <FaArrowRight />
                              </Button>
                            </Link>
                          )}
                        </div>
                      </LogField>
                    )}

                    <LogField label="IP Address">{log.ipAddress || 'N/A'}</LogField>

                    <LogField label="User Agent">
                      <span
                        className="truncate max-w-full md:max-w-xs inline-block align-bottom"
                        title={log.userAgent}
                      >
                        {log.userAgent || 'N/A'}
                      </span>
                    </LogField>

                    <LogField label="Event ID">
                      <span className="break-all">{log.id}</span>
                    </LogField>

                    <LogField label="Timestamp">{verboseTimeStamp}</LogField>
                  </div>

                  {hasChanges && (
                    <div className="space-y-2">
                      <h4 className="text-xs font-semibold text-neutral-500 uppercase tracking-wider">
                        Changes
                      </h4>
                      {isMemberDeletion ? (
                        <MemberAuditCard variant="removed" />
                      ) : isMemberCreation ? (
                        <MemberAuditCard variant="created" />
                      ) : isSaDeletion ? (
                        <ServiceAccountAuditCard variant="removed" />
                      ) : isSaCreation ? (
                        <ServiceAccountAuditCard variant="created" />
                      ) : (
                        <ChangeDiff oldVals={oldValues} newVals={newValues} />
                      )}
                    </div>
                  )}
                </div>
              </Disclosure.Panel>
            </td>
          </Transition>
        </>
      )}
    </Disclosure>
  )
}

const SkeletonRow = ({ rows }: { rows: number }) => {
  const SKELETON_BASE = 'bg-neutral-300 dark:bg-neutral-700 animate-pulse'

  return (
    <>
      {[...Array(rows)].map((_, n) => (
        <tr
          key={n}
          className="py-4 border-b border-neutral-500/20 transition duration-300 ease-in-out"
        >
          <td className="px-1.5 md:px-6 py-2 border-l border-l-transparent">
            <FaChevronRight className="text-neutral-300 dark:text-neutral-700 animate-pulse text-xs" />
          </td>
          <td className="whitespace-nowrap px-2 md:px-6 py-2">
            <div className="flex items-center gap-1.5 md:gap-2 text-xs">
              <div className="shrink-0 rounded-full flex items-center justify-center size-5 bg-neutral-400/30" />
              <div className={`${SKELETON_BASE} h-4 w-12 md:w-32 rounded-md`} />
            </div>
          </td>
          <td className="whitespace-nowrap px-2 md:px-6 py-2">
            <div className="flex items-center gap-2 -ml-1">
              <span className="h-1.5 w-1.5 rounded-full bg-neutral-400 shrink-0" />
              <div className={`${SKELETON_BASE} h-4 md:h-6 w-28 md:w-20 rounded-md`} />
            </div>
          </td>
          <td className="hidden md:table-cell whitespace-nowrap px-6 py-2">
            <div className={`${SKELETON_BASE} h-6 w-24 rounded-md`} />
          </td>
          <td className="hidden md:table-cell px-6 py-2">
            <div className={`${SKELETON_BASE} h-6 w-48 rounded-md`} />
          </td>
          <td className="whitespace-nowrap px-2 md:px-6 py-2">
            <div className={`${SKELETON_BASE} h-4 md:h-6 w-14 md:w-20 rounded-md`} />
          </td>
        </tr>
      ))}
    </>
  )
}

export default function AuditLogs() {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const tableColSpan = useResponsiveColSpan(4, 6)
  const team = organisation?.name || ''

  const [activeTab, setActiveTab] = useState<string>('all')
  const [queryStart, setQueryStart] = useState<number>(LOGS_START_DATE)
  const [queryEnd, setQueryEnd] = useState<number>(getCurrentTimeStamp())
  const [eventTypes, setEventTypes] = useState<string[]>([])
  const [selectedMember, setSelectedMember] = useState<OrganisationMemberType | null>(null)
  const [selectedAccount, setSelectedAccount] = useState<ServiceAccountType | null>(null)
  const [dateRange, setDateRange] = useState<'7' | '30' | '90' | 'custom' | null>(null)
  const [memberQuery, setMemberQuery] = useState('')

  useEffect(() => {
    const now = getCurrentTimeStamp()
    if (dateRange === '7') {
      setQueryStart(now - 7 * DAY)
      setQueryEnd(now)
    } else if (dateRange === '30') {
      setQueryStart(now - 30 * DAY)
      setQueryEnd(now)
    } else if (dateRange === '90') {
      setQueryStart(now - 90 * DAY)
      setQueryEnd(now)
    } else if (dateRange === null) {
      setQueryStart(LOGS_START_DATE)
      setQueryEnd(getCurrentTimeStamp())
    }
  }, [dateRange])

  const activeTabDef = RESOURCE_TABS.find((t) => t.key === activeTab)!
  const isTokensTab = activeTab === 'tokens'

  const { data, loading, fetchMore, refetch, networkStatus } = useQuery(GetAuditLogs, {
    variables: {
      organisationId: organisation?.id,
      start: queryStart,
      end: queryEnd,
      resourceType: isTokensTab ? null : activeTabDef.resourceType,
      // Tokens tab spans multiple resource_type values — filter server-side.
      resourceTypes: isTokensTab ? TOKEN_RESOURCE_TYPES : null,
      eventTypes: eventTypes.length ? eventTypes : null,
      actorId: selectedMember?.id ?? selectedAccount?.id ?? null,
      offset: 0,
      limit: DEFAULT_PAGE_SIZE,
    },
    fetchPolicy: 'network-only',
    notifyOnNetworkStatusChange: true,
    skip: !organisation,
  })

  const { data: membersData } = useQuery(GetOrganisationMembers, {
    variables: { organisationId: organisation?.id },
    skip: !organisation,
  })

  const { data: saData } = useQuery(GetServiceAccounts, {
    variables: { orgId: organisation?.id },
    skip: !organisation,
  })

  const isRefetching = networkStatus === NetworkStatus.refetch || loading
  const isFetchingMore = networkStatus === NetworkStatus.fetchMore

  const logs: AuditEventType[] = (data?.auditLogs?.logs || []).filter(
    Boolean
  ) as AuditEventType[]

  const totalCount = data?.auditLogs?.count || 0
  const endOfList = logs.length >= totalCount

  // The Count component animates `from` → `to`. Reset always-from-0
  // animation was making transient values (e.g. "6" mid-tween) look
  // like the final count to users glancing during tab switches.
  const prevTotalCount = useRef(0)
  useEffect(() => {
    prevTotalCount.current = totalCount
  }, [totalCount])

  const members: OrganisationMemberType[] = (membersData?.organisationMembers || []).filter(
    Boolean
  ) as OrganisationMemberType[]

  const serviceAccounts: ServiceAccountType[] = (saData?.serviceAccounts || []).filter(
    Boolean
  ) as ServiceAccountType[]

  const userCanReadLogs = organisation
    ? userHasPermission(organisation?.role?.permissions, 'Logs', 'read', false)
    : false

  const handleRefetch = async () => {
    // Custom range: re-fetch the user-supplied window unchanged.
    if (dateRange === 'custom') {
      await refetch()
      return
    }
    // Sliding windows: advance the end (and start, where it slides too)
    // in React state. Without updating state, the next render rebuilds
    // variables prop from stale `queryEnd`/`queryStart` — useQuery sees
    // a variable change and re-fetches with the older window, undoing
    // the refresh. setState here triggers useQuery's own refetch via
    // its variable-change detection, so no explicit refetch call needed.
    const now = Date.now()
    if (dateRange === '7') setQueryStart(now - 7 * DAY)
    else if (dateRange === '30') setQueryStart(now - 30 * DAY)
    else if (dateRange === '90') setQueryStart(now - 90 * DAY)
    // dateRange === null keeps queryStart at LOGS_START_DATE.
    setQueryEnd(now)
  }

  const loadMore = () => {
    if (loading || isFetchingMore) return
    // Merging is handled by the typePolicy in apollo/client.ts.
    fetchMore({ variables: { offset: logs.length } })
  }

  const clearFilters = () => {
    setEventTypes([])
    setSelectedMember(null)
    setSelectedAccount(null)
    setDateRange(null)
    setQueryStart(LOGS_START_DATE)
    setQueryEnd(getCurrentTimeStamp())
  }

  const hasActiveFilters =
    eventTypes.length > 0 ||
    selectedMember !== null ||
    selectedAccount !== null ||
    dateRange !== null

  const filterCategoryTitleStyle =
    'text-[11px] font-semibold text-neutral-500 tracking-widest uppercase'

  function formatTimestampForInput(ts: number): string {
    const date = new Date(ts)
    const pad = (n: number) => n.toString().padStart(2, '0')
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
  }

  return (
    <>
      {userCanReadLogs ? (
        <div className="w-full text-black dark:text-white flex flex-col">
          {/* Resource type tabs. overflow-x-auto lives on the wrapper so the
              -mb-px underline isn't clipped. The backend scopes non-global
              roles to their accessible apps/envs and excludes 'stream' events
              (org-wide egress config), so that tab would be permanently empty
              for them — hide it. */}
          <div className="w-full overflow-x-auto">
            <div className="flex gap-0 w-full min-w-max border-b border-neutral-500/20 px-3 sm:px-4 lg:px-6">
              {RESOURCE_TABS.filter(
                (tab) =>
                  tab.key !== 'stream' ||
                  userHasGlobalAccess(organisation?.role?.permissions)
              ).map((tab) => (
                <button
                  key={tab.key}
                  onClick={() => setActiveTab(tab.key)}
                  className={clsx(
                    'p-2 text-xs font-medium whitespace-nowrap border-b -mb-px transition-colors focus:outline-none',
                    activeTab === tab.key
                      ? 'border-emerald-500 font-semibold text-zinc-900 dark:text-zinc-100'
                      : 'border-transparent text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-100 cursor-pointer'
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {/* Toolbar */}
          <div className="flex w-full justify-between p-4 sticky top-0 z-5 bg-neutral-200 dark:bg-neutral-900">
            <span className="text-neutral-500 font-light text-base">
              <span>{totalCount >= COUNT_ACCURACY_THRESHOLD ? '~' : ''}</span>
              {totalCount !== undefined && (
                <Count from={prevTotalCount.current} to={totalCount} />
              )}{' '}
              <span>Events</span>
            </span>

            <div className="flex items-center gap-2">
              {/* Filter menu */}
              {/* md:relative — below md the panel anchors to the sticky toolbar (full width)
                  instead of this button wrapper, so it can't overflow the left viewport edge */}
              <Menu as="div" className="md:relative inline-block text-left">
                {({ open }) => (
                  <>
                    <div className="relative">
                      <Menu.Button as={Fragment}>
                        <div className="relative">
                          <Button variant="secondary" title="Filter logs">
                            <FaFilter /> Filter
                          </Button>
                          {hasActiveFilters && (
                            <span className="absolute -top-0 -right-0 h-2 w-2 rounded-full bg-emerald-500" />
                          )}
                        </div>
                      </Menu.Button>
                    </div>

                    <Transition
                      as={Fragment}
                      enter="transition duration-100 ease-out"
                      enterFrom="transform scale-95 opacity-0"
                      enterTo="transform scale-100 opacity-100"
                      leave="transition duration-75 ease-out"
                      leaveFrom="transform scale-100 opacity-100"
                      leaveTo="transform scale-95 opacity-0"
                    >
                      <Menu.Items
                        static
                        className="absolute -left-3 -right-3 sm:-left-4 sm:-right-4 md:left-auto md:right-0 md:w-96 mt-2 z-30 p-4 rounded-md shadow-xl bg-neutral-300/50 dark:bg-neutral-900/60 backdrop-blur-lg ring-1 ring-neutral-500/20 space-y-6"
                      >
                        {/* Event types */}
                        <div className="space-y-2">
                          <div className={filterCategoryTitleStyle}>Event Type</div>
                          <div className="flex flex-wrap gap-2">
                            {(
                              [
                                { code: 'C', label: 'Create', color: 'emerald' },
                                { code: 'U', label: 'Update', color: 'yellow' },
                                { code: 'R', label: 'Read', color: 'blue' },
                                { code: 'D', label: 'Delete', color: 'red' },
                                { code: 'A', label: 'Access', color: 'purple' },
                              ] as const
                            ).map((ev) => (
                              <Button
                                key={ev.code}
                                type="button"
                                variant={eventTypes.includes(ev.code) ? 'primary' : 'secondary'}
                                onClick={() =>
                                  setEventTypes((prev) =>
                                    prev.includes(ev.code)
                                      ? prev.filter((c) => c !== ev.code)
                                      : [...prev, ev.code]
                                  )
                                }
                              >
                                <span
                                  className={clsx(
                                    'text-2xs',
                                    {
                                      emerald: 'text-emerald-500',
                                      yellow: 'text-yellow-500',
                                      blue: 'text-blue-500',
                                      red: 'text-red-500',
                                      purple: 'text-purple-500',
                                    }[ev.color]
                                  )}
                                >
                                  {eventTypes.includes(ev.code) ? <FaCheckCircle /> : <FaCircle />}
                                </span>{' '}
                                <span className="text-xs">{ev.label}</span>
                              </Button>
                            ))}
                          </div>
                        </div>

                        {/* Account filter (users + service accounts) */}
                        <div className="space-y-2">
                          <div className={filterCategoryTitleStyle}>Account</div>
                          <Combobox
                            value={selectedMember || (selectedAccount as any)}
                            by="id"
                            onChange={(val) => {
                              if (!val) {
                                setSelectedMember(null)
                                setSelectedAccount(null)
                                return
                              }

                              if ('fullName' in val || 'email' in val) {
                                setSelectedMember(val as OrganisationMemberType)
                                setSelectedAccount(null)
                              } else {
                                setSelectedAccount(val as ServiceAccountType)
                                setSelectedMember(null)
                              }
                            }}
                          >
                            {({ open }) => (
                              <>
                                <div className="relative">
                                  <Combobox.Input
                                    className="w-full bg-neutral-200 dark:bg-neutral-800 rounded-md p-2 text-sm"
                                    onChange={(e) => setMemberQuery(e.target.value)}
                                    displayValue={(val: any) => {
                                      if (!val) return ''
                                      return 'fullName' in val || 'email' in val
                                        ? val.fullName || val.email
                                        : val.name
                                    }}
                                    placeholder="Search accounts"
                                  />
                                  <Combobox.Button className="absolute inset-y-0 right-2 flex items-center">
                                    <FaChevronDown className="text-neutral-500" />
                                  </Combobox.Button>
                                </div>
                                {open && (
                                  <Combobox.Options as={Fragment}>
                                    <div className="absolute z-10 mt-1 w-full max-h-60 overflow-y-auto bg-neutral-200 dark:bg-neutral-800 rounded-md p-2 shadow-xl space-y-1">
                                      {[...members, ...serviceAccounts]
                                        .filter((item) => {
                                          if (!memberQuery) return true
                                          const q = memberQuery.toLowerCase()
                                          if ('name' in item) {
                                            return item.name.toLowerCase().includes(q)
                                          }
                                          return (
                                            (item.fullName || '').toLowerCase().includes(q) ||
                                            (item.email || '').toLowerCase().includes(q)
                                          )
                                        })
                                        .map((item) => (
                                          <Combobox.Option
                                            key={item.id}
                                            value={item}
                                            as={Fragment}
                                          >
                                            {({ active, selected }) => (
                                              <div
                                                className={clsx(
                                                  'flex items-center justify-between px-2 py-1 rounded-md cursor-pointer text-xs',
                                                  active && 'bg-neutral-300 dark:bg-neutral-700'
                                                )}
                                              >
                                                <div className="flex items-center gap-1">
                                                  <Avatar
                                                    member={
                                                      item.__typename === 'OrganisationMemberType'
                                                        ? (item as OrganisationMemberType)
                                                        : undefined
                                                    }
                                                    serviceAccount={
                                                      item.__typename === 'ServiceAccountType'
                                                        ? (item as ServiceAccountType)
                                                        : undefined
                                                    }
                                                    size="sm"
                                                  />
                                                  <span>
                                                    {'name' in item
                                                      ? item.name
                                                      : item.fullName || item.email}
                                                  </span>
                                                </div>
                                                {selected && (
                                                  <FaCheckCircle className="text-emerald-500" />
                                                )}
                                              </div>
                                            )}
                                          </Combobox.Option>
                                        ))}
                                    </div>
                                  </Combobox.Options>
                                )}
                              </>
                            )}
                          </Combobox>
                        </div>

                        {/* Date range */}
                        <div className="space-y-2">
                          <div className={filterCategoryTitleStyle}>Date range</div>
                          <RadioGroup
                            value={dateRange}
                            onChange={setDateRange}
                            className="flex gap-2 flex-wrap"
                          >
                            {[
                              { value: '7', label: 'Last 7d' },
                              { value: '30', label: 'Last 30d' },
                              { value: '90', label: 'Last 90d' },
                              { value: 'custom', label: 'Custom' },
                            ].map(({ value, label }) => (
                              <RadioGroup.Option key={value} value={value} as={Fragment}>
                                {({ checked }) => (
                                  <Button
                                    type="button"
                                    variant={checked ? 'primary' : 'secondary'}
                                    classString="text-xs py-0.5 px-2"
                                  >
                                    {checked ? (
                                      <FaCheckCircle className="text-emerald-500" />
                                    ) : (
                                      <FaCircle />
                                    )}{' '}
                                    <span>{label}</span>
                                  </Button>
                                )}
                              </RadioGroup.Option>
                            ))}
                          </RadioGroup>
                          {dateRange === 'custom' && (
                            <div className="flex flex-col gap-2">
                              <div className="flex justify-between items-center gap-2">
                                <label className="text-neutral-500 text-2xs w-8">Start</label>
                                <input
                                  type="datetime-local"
                                  className="flex-1 p-1 rounded-md bg-neutral-200 dark:bg-neutral-800 text-xs"
                                  value={formatTimestampForInput(queryStart)}
                                  onChange={(e) =>
                                    setQueryStart(new Date(e.target.value).getTime())
                                  }
                                />
                              </div>
                              <div className="flex justify-between items-center gap-2">
                                <label className="text-neutral-500 text-2xs w-8">End</label>
                                <input
                                  type="datetime-local"
                                  className="flex-1 p-1 rounded-md bg-neutral-200 dark:bg-neutral-800 text-xs"
                                  value={formatTimestampForInput(queryEnd)}
                                  onChange={(e) => setQueryEnd(new Date(e.target.value).getTime())}
                                />
                              </div>
                            </div>
                          )}
                        </div>

                        <div className="flex justify-end pt-2">
                          <Button
                            variant="outline"
                            disabled={!hasActiveFilters}
                            onClick={clearFilters}
                          >
                            <FaArrowRotateLeft /> Reset filter
                          </Button>
                        </div>
                      </Menu.Items>
                    </Transition>
                  </>
                )}
              </Menu>

              {/* Refresh */}
              <Button variant="secondary" onClick={handleRefetch} disabled={isRefetching}>
                <FiRefreshCw
                  size={20}
                  className={clsx('mr-1', isRefetching ? 'animate-spin' : '')}
                />{' '}
                Refresh
              </Button>
            </div>
          </div>

          {/* Table */}
          <div className="overflow-x-auto md:overflow-visible">
            <table className="table-fixed w-full text-left text-sm">
            {/* sticky is md+ only: below md the overflow-x-auto wrapper is the scrollport,
                so the offset would permanently shift the thead down over the first rows */}
            <thead className="border-b-2 border-neutral-500/20 md:sticky md:top-[58px] z-1 bg-neutral-200/50 dark:bg-neutral-900/60 backdrop-blur-lg md:shadow-xl">
              {/* Below md only Actor / Event / Time render — enough to identify an
                  event at a glance; full details are in the expanded row */}
              <tr className="text-gray-500 uppercase text-2xs tracking-wider">
                <th className="w-6 md:w-10"></th>
                <th className="px-2 py-2 md:px-6 md:py-4 w-24 md:w-48">Actor</th>
                <th className="px-2 py-2 md:px-6 md:py-4 md:w-28">Event</th>
                <th className="hidden md:table-cell px-6 py-4 w-44">Resource</th>
                <th className="hidden md:table-cell px-6 py-4">Description</th>
                <th className="px-2 py-2 md:px-6 md:py-4 w-28 md:w-32">Time</th>
              </tr>
            </thead>
            <tbody className="h-full">
              {logs.map((log, n) => (
                <Fragment key={log.id}>
                  {n !== 0 && n % DEFAULT_PAGE_SIZE === 0 && (
                    <tr>
                      <td colSpan={tableColSpan}>
                        <div className="flex items-center justify-center bg-zinc-300 dark:bg-zinc-800 py-0.5 text-neutral-500 text-xs">
                          Page {n / DEFAULT_PAGE_SIZE + 1}
                        </div>
                      </td>
                    </tr>
                  )}
                  <LogRow
                    log={log}
                    members={members}
                    serviceAccounts={serviceAccounts}
                    team={team}
                    colSpan={tableColSpan}
                  />
                </Fragment>
              ))}

              {loading && <SkeletonRow rows={DEFAULT_PAGE_SIZE} />}

              <tr className="h-40">
                <td colSpan={tableColSpan}>
                  <div className="flex justify-center px-6 py-4 text-neutral-500 font-medium">
                    {!endOfList && (
                      <Button
                        variant="secondary"
                        onClick={loadMore}
                        disabled={isFetchingMore || endOfList}
                      >
                        <FiChevronsDown /> Load more
                      </Button>
                    )}
                    {endOfList && <span>{`No${logs.length ? ' more ' : ' '}logs to show`}</span>}
                  </div>
                </td>
              </tr>
            </tbody>
            </table>
          </div>
        </div>
      ) : (
        <EmptyState
          title="Access restricted"
          subtitle="You don't have the permissions required to view audit logs."
          graphic={
            <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
              <FaBan />
            </div>
          }
        >
          <></>
        </EmptyState>
      )}
    </>
  )
}
