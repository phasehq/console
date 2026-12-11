'use client'

import { GetAppSecretsLogs } from '@/graphql/queries/secrets/getAppSecretsLogs.gql'
import { GetSecretReadEventSecrets } from '@/graphql/queries/secrets/getSecretReadEventSecrets.gql'
import { NetworkStatus, useQuery } from '@apollo/client'
import {
  ApiSecretEventEventTypeChoices,
  EnvironmentKeyType,
  ReadEventSecretType,
  SecretLogEntryType,
  OrganisationMemberType,
  ServiceAccountType,
  MemberType,
  EnvironmentType,
} from '@/apollo/graphql'
import { Disclosure, Menu, Transition } from '@headlessui/react'
import clsx from 'clsx'
import {
  FaArrowRight,
  FaBan,
  FaChevronRight,
  FaExternalLinkAlt,
  FaChevronDown,
  FaCircle,
  FaCheckCircle,
  FaKey,
  FaRobot,
} from 'react-icons/fa'
import { FiRefreshCw, FiChevronsDown } from 'react-icons/fi'
import { relativeTimeFromDates } from '@/utils/time'
import { ReactNode, Fragment, useContext, useEffect, useRef, useState } from 'react'
import { Button } from '@/components/common/Button'
import { Count } from 'reaviz'
import { Avatar } from '../common/Avatar'
import { PhaseActor } from '../common/PhaseActor'
import { DeletedActor } from '../common/DeletedActor'
import { KeyringContext } from '@/contexts/keyringContext'
import { organisationContext } from '@/contexts/organisationContext'
import { useParams } from 'next/navigation'
import Link from 'next/link'
import {
  getUserKxPublicKey,
  getUserKxPrivateKey,
  decryptAsymmetric,
  envKeyring,
  EnvKeypair,
} from '@/utils/crypto'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { useResponsiveColSpan } from '@/hooks/useResponsiveColSpan'
import { EmptyState } from '../common/EmptyState'
import { Combobox, RadioGroup } from '@headlessui/react'
import { FaFilter } from 'react-icons/fa'
import { GetAppAccounts } from '@/graphql/queries/apps/getAppAccounts.gql'
import { GetAppEnvironments } from '@/graphql/queries/secrets/getAppEnvironments.gql'
import { FaArrowRotateLeft } from 'react-icons/fa6'
import { appSecretsUrl } from '@/utils/appLinks'

// The historical start date for all log data (May 1st, 2023)
const LOGS_START_DATE = 1682904457000

// One day in ms
const DAY = 24 * 60 * 60 * 1000

const getCurrentTimeStamp = () => Date.now()

type EnvKey = {
  envId: string
  keys: EnvKeypair
}

export default function SecretLogs(props: { app: string }) {
  const appId = props.app
  const DEFAULT_PAGE_SIZE = 25
  const loglistEndRef = useRef<HTMLTableCellElement>(null)

  const [envKeys, setEnvKeys] = useState<EnvKey[]>([])

  /* ---------------------- 🔍 Filter state ---------------------- */
  const [queryStart, setQueryStart] = useState<number>(LOGS_START_DATE)
  const [queryEnd, setQueryEnd] = useState<number>(getCurrentTimeStamp())
  const [eventTypes, setEventTypes] = useState<string[]>([])
  const [selectedUser, setSelectedUser] = useState<OrganisationMemberType | null>(null)
  const [selectedAccount, setSelectedAccount] = useState<ServiceAccountType | null>(null)
  const [selectedEnvironment, setSelectedEnvironment] = useState<EnvironmentType | null>(null)
  const [dateRange, setDateRange] = useState<'7' | '30' | '90' | 'custom' | null>(null)
  const [accountQuery, setAccountQuery] = useState('')
  const [envQuery, setEnvQuery] = useState('')

  const { data: accountsData } = useQuery(GetAppAccounts, {
    variables: { appId: props.app },
  })

  const { data: envsData } = useQuery(GetAppEnvironments, {
    variables: { appId: props.app },
  })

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

  const { data, loading, fetchMore, refetch, networkStatus } = useQuery(GetAppSecretsLogs, {
    variables: {
      appId: props.app,
      start: queryStart,
      end: queryEnd,
      eventTypes: eventTypes.length ? eventTypes : null,
      memberId: selectedUser ? selectedUser.id : selectedAccount ? selectedAccount.id : null,
      memberType: selectedUser ? MemberType.User : selectedAccount ? MemberType.Service : null,
      environmentId: selectedEnvironment ? selectedEnvironment.id : null,
    },
    fetchPolicy: 'network-only',
    notifyOnNetworkStatusChange: true,
  })

  const isRefetching = networkStatus === NetworkStatus.refetch || loading
  const isFetchingMore = networkStatus === NetworkStatus.fetchMore

  const handleRefetch = async () => {
    const now = Date.now()
    setLastPageShort(false)

    await refetch({
      appId: props.app,
      start: queryStart,
      end: dateRange === 'custom' ? queryEnd : now,
      eventTypes: eventTypes.length ? eventTypes : null,
      memberId: selectedUser?.id ?? selectedAccount?.id ?? null,
      memberType: selectedUser ? MemberType.User : selectedAccount ? MemberType.Service : null,
      pageSize: DEFAULT_PAGE_SIZE,
    })
  }

  const logs: Array<SecretLogEntryType> = data?.secretLogs.logs || []
  const totalCount = data?.secretLogs.count || 0
  // The count is an estimate, so the list ends where a page comes back short
  const [lastPageShort, setLastPageShort] = useState(false)
  const endOfList = lastPageShort || logs.length < DEFAULT_PAGE_SIZE

  const memberOptions: OrganisationMemberType[] = accountsData?.appUsers ?? []
  const accountOptions: ServiceAccountType[] = accountsData?.appServiceAccounts ?? []

  const envOptions: EnvironmentType[] = envsData?.appEnvironments ?? []

  const { activeOrganisation: organisation } = useContext(organisationContext)
  const { keyring } = useContext(KeyringContext)

  const { hasPermission } = useAppPermissions(props.app)

  const userCanReadLogs = hasPermission('Logs', 'read', true)

  // Environment + Secret columns are hidden below md
  const tableColSpan = useResponsiveColSpan(4, 6)

  /**
   * Fetches logs for the app with the given start and end timestamps,
   * and then adds the result of the query to the current log list.
   *
   * @param {number} start - Start datetime as unix timestamp (ms)
   * @param {number} end - End datetime as unix timestamp (ms)
   *
   * @returns {void}
   */
  const loadMore = () => {
    if (loading || isFetchingMore) return

    // Older than the last entry shown, to the microsecond: entries written
    // together share a millisecond, and paging by that would skip them
    const before = logs.length > 0 ? logs[logs.length - 1].timestamp : null

    fetchMore({
      variables: { before },
      updateQuery: (prev, { fetchMoreResult }) => {
        if (!fetchMoreResult?.secretLogs?.logs?.length) {
          return prev
        }

        return {
          ...prev,
          secretLogs: {
            ...prev.secretLogs,
            logs: [...prev.secretLogs.logs, ...fetchMoreResult.secretLogs.logs],
            count: prev.secretLogs.count,
          },
          environmentKeys: prev.environmentKeys,
        }
      },
    }).then(({ data: page }) => {
      if ((page?.secretLogs?.logs?.length ?? 0) < DEFAULT_PAGE_SIZE) setLastPageShort(true)
    })
  }

  // A new query starts a new list
  useEffect(() => {
    setLastPageShort(false)
  }, [queryStart, queryEnd, eventTypes, selectedUser, selectedAccount, selectedEnvironment])

  useEffect(() => {
    const initEnvKeys = async () => {
      const keys = [] as EnvKey[]

      const unwrapKeyPromises = data.environmentKeys.map(async (envKey: EnvironmentKeyType) => {
        const { wrappedSeed } = envKey

        const userKxKeys = {
          publicKey: await getUserKxPublicKey(keyring!.publicKey),
          privateKey: await getUserKxPrivateKey(keyring!.privateKey),
        }
        const seed = await decryptAsymmetric(
          wrappedSeed,
          userKxKeys.privateKey,
          userKxKeys.publicKey
        )

        const { publicKey, privateKey } = await envKeyring(seed)

        keys.push({
          envId: envKey.environment.id,
          keys: { publicKey, privateKey },
        })
      })

      await Promise.all(unwrapKeyPromises)

      setEnvKeys(keys)
    }

    if (data && keyring) initEnvKeys()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, keyring])

  /**
   * The secrets one fetch returned, loaded when its row is opened. A fetch is
   * logged once however many secrets it returned, so the list is not on the row.
   */
  const FetchedSecrets = (props: { log: SecretLogEntryType }) => {
    const { log } = props

    const team = useParams<{ team: string }>()?.team ?? ''

    const { data, loading, error } = useQuery(GetSecretReadEventSecrets, {
      variables: { appId, environmentId: log.environment.id, logId: log.id },
    })

    const [secrets, setSecrets] = useState<ReadEventSecretType[] | null>(null)

    useEffect(() => {
      const decryptKeys = async () => {
        const envKeyPair = envKeys.find((envKey) => envKey.envId === log.environment.id)
        if (!envKeyPair) return

        const { publicKey, privateKey } = envKeyPair.keys
        const fetched: ReadEventSecretType[] = data.secretReadEventSecrets ?? []

        const decrypted = await Promise.all(
          fetched.map(async (secret) => ({
            ...secret,
            // A secret that no longer exists has no key left to decrypt
            key: secret.key ? await decryptAsymmetric(secret.key, privateKey, publicKey) : '',
          }))
        )
        const name = (secret: ReadEventSecretType) => `${secret.path ?? ''}/${secret.key}`
        // As the secrets page lists them: by path and key, deleted ones last
        setSecrets(
          decrypted.sort(
            (a, b) => Number(a.deleted) - Number(b.deleted) || name(a).localeCompare(name(b))
          )
        )
      }

      if (data && envKeys.length > 0) decryptKeys()
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [data])

    if (error) return <span className="text-red-500">Could not load the secrets.</span>

    if (loading || !secrets)
      return (
        <div className="space-y-1.5">
          {[...Array(Math.min(log.secretCount, 4))].map((_, n) => (
            <div
              key={n}
              className="bg-neutral-300 dark:bg-neutral-700 animate-pulse h-3.5 w-48 rounded-md"
            />
          ))}
        </div>
      )

    if (secrets.length === 0)
      return (
        <span className="font-sans text-neutral-500">
          The list of secrets is no longer available.
        </span>
      )

    return (
      <ul className="max-h-64 overflow-y-auto space-y-1 ph-no-capture">
        {secrets.map((secret) => (
          <li key={secret.id} className="flex items-center gap-2">
            {secret.deleted ? (
              <span className="font-sans text-neutral-500">Deleted secret</span>
            ) : (
              <Link
                className="hover:text-emerald-500 transition ease"
                href={appSecretsUrl(team, appId, {
                  envId: log.environment.id,
                  path: secret.path ?? '/',
                  secretId: secret.id,
                })}
              >
                {`${secret.path && secret.path !== '/' ? `${secret.path}/` : ''}${secret.key}`}
              </Link>
            )}
            <span className="text-neutral-500">v{secret.version}</span>
          </li>
        ))}
      </ul>
    )
  }

  const LogRow = (props: { log: SecretLogEntryType }) => {
    const { log } = props

    const team = useParams<{ team: string }>()?.team ?? ''

    const [decryptedEvent, setDecryptedEvent] = useState<SecretLogEntryType | null>(null)

    // A fetch of several secrets is one entry. Its secrets load when it is opened.
    const isFetch = log.secretCount > 1

    useEffect(() => {
      const decryptSecretEvent = async () => {
        const event = log

        const decryptedEvent = structuredClone(event)

        const envKeyPair = envKeys.find((envKey) => envKey.envId === event.environment.id)

        const { publicKey, privateKey } = envKeyPair!.keys

        // Decrypt event fields. A fetch of several secrets has no key of its
        // own, and nor has a read of a secret that no longer exists.
        if (event.key)
          decryptedEvent!.key = await decryptAsymmetric(event!.key, privateKey, publicKey)

        setDecryptedEvent(decryptedEvent)
      }

      if (log && envKeys.length > 0) decryptSecretEvent()
    }, [log])

    // What the entry is about: the secret's path and key, or how many secrets
    const subject = () => {
      if (isFetch) return `${log.secretCount} secrets`
      if (!decryptedEvent?.key) return 'Deleted secret'
      const path = decryptedEvent.path
      return `${path && path !== '/' ? `${path}/` : ''}${decryptedEvent.key}`
    }

    const relativeTimeStamp = () => {
      return relativeTimeFromDates(new Date(log.timestamp))
    }

    const verboseTimeStamp = () => {
      const date = new Date(log.timestamp)
      return date.toISOString()
    }

    const LogField = (props: { label: string; children: ReactNode }) => {
      return (
        <div className="space-y-0.5">
          <div className="text-2xs font-medium uppercase tracking-wider text-neutral-500">
            {props.label}
          </div>
          <div className="text-2xs md:text-xs font-medium font-mono">{props.children}</div>
        </div>
      )
    }

    const getEventTypeColor = (eventType: ApiSecretEventEventTypeChoices) => {
      if (eventType === ApiSecretEventEventTypeChoices.C) return 'bg-emerald-500'
      if (eventType === ApiSecretEventEventTypeChoices.U) return 'bg-yellow-500'
      if (eventType === ApiSecretEventEventTypeChoices.R) return 'bg-blue-500'
      if (eventType === ApiSecretEventEventTypeChoices.D) return 'bg-red-500'
    }

    const getEventTypeText = (eventType: ApiSecretEventEventTypeChoices) => {
      if (eventType === ApiSecretEventEventTypeChoices.C) return 'Created secret'
      if (eventType === ApiSecretEventEventTypeChoices.U) return 'Updated secret'
      if (eventType === ApiSecretEventEventTypeChoices.R)
        return isFetch ? `Read ${log.secretCount} secrets` : 'Read secret'
      if (eventType === ApiSecretEventEventTypeChoices.D) return 'Deleted secret'
    }

    // 'row' renders compact: first name only below md, truncating, with a
    // shrink-proof avatar. 'panel' always shows the full name.
    const logCreatedBy = (log: SecretLogEntryType, variant: 'row' | 'panel' = 'panel') => {
      const textStyle = 'text-2xs md:text-xs font-medium text-zinc-900 dark:text-zinc-100'

      if (log.user) {
        const name = log.user.fullName || log.user.email
        return (
          <div className={clsx('flex items-center gap-1 min-w-0', textStyle)}>
            <span className="shrink-0">
              <Avatar member={log.user} size="sm" />
            </span>
            {variant === 'row' ? (
              <>
                <span className="min-w-0 truncate md:hidden">{name?.split(' ')[0]}</span>
                <span className="min-w-0 truncate hidden md:inline">{name}</span>
              </>
            ) : (
              name
            )}
          </div>
        )
      } else if (log.serviceToken)
        return (
          <div className={clsx('flex items-center gap-1 min-w-0', textStyle)}>
            <FaKey className="shrink-0" />{' '}
            <span className="min-w-0 truncate">
              {log.serviceToken ? log.serviceToken.name : 'Service token'}
            </span>
          </div>
        )
      else if (log.serviceAccount)
        return (
          <div
            className={clsx(
              'flex items-center gap-1 min-w-0',
              textStyle,
              log.serviceAccount.deletedAt && 'grayscale'
            )}
          >
            <span className="shrink-0">
              <Avatar serviceAccount={log.serviceAccount} size="sm" />
            </span>
            <span
              className={clsx(
                'min-w-0 truncate',
                log.serviceAccount.deletedAt ? 'line-through' : ''
              )}
            >
              {log.serviceAccount.name}
            </span>
            {log.serviceAccount.deletedAt && (
              <span className="text-neutral-500 font-normal whitespace-nowrap">(Deleted)</span>
            )}
            {/* {log.serviceAccountToken && !log.serviceAccount.deletedAt && (
              <span className={clsx(log.serviceAccountToken.deletedAt ? 'line-through' : '')}>
                ({log.serviceAccountToken.name})
              </span>
            )} */}
          </div>
        )
      if (log.actorDeleted) return <DeletedActor className={clsx('font-normal', textStyle)} />
      // Engine-driven event (rotation mint/rotate). No actor.
      return <PhaseActor size="sm" className={textStyle} />
    }

    if (!decryptedEvent) return <SkeletonRow rows={1} />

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
                  open ? 'border-l-emerald-500 ' : 'border-l-transparent'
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
                <div className="text-2xs md:text-xs flex items-center gap-1.5 md:gap-2 min-w-0 text-neutral-500">
                  {logCreatedBy(log, 'row')}
                </div>
              </td>
              <td className="whitespace-nowrap px-2 md:px-6 py-2">
                <div className="flex flex-row items-center gap-2 -ml-1 min-w-0">
                  <span
                    className={clsx(
                      'h-1.5 w-1.5 rounded-full shrink-0',
                      getEventTypeColor(log.eventType)
                    )}
                  ></span>
                  <div className="hidden md:block text-zinc-800 dark:text-zinc-200 text-xs font-medium">
                    {getEventTypeText(log.eventType)}
                  </div>
                  {/* On mobile the secret path/key doubles as the event summary;
                      the event type text lives in the expanded view */}
                  <div className="md:hidden min-w-0 truncate font-mono ph-no-capture text-2xs font-medium text-zinc-800 dark:text-zinc-200">
                    {subject()}
                  </div>
                </div>
              </td>
              <td className="hidden md:table-cell truncate px-6 py-2 text-xs">
                {log.environment.name}
              </td>
              <td className="hidden md:table-cell truncate pl-6 py-2 font-mono ph-no-capture text-xs font-medium">
                {subject()}
              </td>
              <td className="whitespace-nowrap px-2 md:px-6 py-2 text-2xs md:text-xs font-medium capitalize">
                {relativeTimeStamp()}
              </td>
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
                colSpan={tableColSpan}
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
                  <div className="grid grid-cols-1 md:grid-cols-3 w-full gap-3">
                    <LogField label="Event">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={clsx(
                            'h-1.5 w-1.5 rounded-full shrink-0',
                            getEventTypeColor(log.eventType)
                          )}
                        />
                        {getEventTypeText(log.eventType)}
                      </div>
                    </LogField>

                    <LogField label="Environment">
                      <div className="flex items-center gap-2 ph-no-capture">
                        {decryptedEvent?.environment.name}
                      </div>
                    </LogField>

                    {!isFetch && (
                      <LogField label="Path">
                        <div className="flex items-center gap-2 ph-no-capture">
                          {decryptedEvent?.path ?? '-'}
                        </div>
                      </LogField>
                    )}

                    {!isFetch && (
                      <LogField label="Key">
                        <div className="flex items-center gap-2 ph-no-capture">
                          {decryptedEvent?.key || (
                            <span className="font-sans text-neutral-500">Deleted secret</span>
                          )}
                        </div>
                      </LogField>
                    )}

                    <LogField label="Created by">
                      <div className="flex items-center gap-2">
                        {logCreatedBy(log)}{' '}
                        {log.serviceAccount && !log.serviceAccount.deletedAt && (
                          <Link
                            href={`/${organisation!.name}/access/service-accounts/${log.serviceAccount.id}`}
                            className="font-sans"
                          >
                            <Button variant="outline">
                              Manage account <FaArrowRight />
                            </Button>
                          </Link>
                        )}
                      </div>
                    </LogField>

                    {log.serviceAccountToken && (
                      <LogField label="Token">
                        <div className="flex items-center gap-2">
                          <FaKey className="text-neutral-500" />
                          <span
                            className={clsx(
                              log.serviceAccountToken.deletedAt ? 'line-through' : ''
                            )}
                          >
                            {log.serviceAccountToken.name}{' '}
                          </span>
                          {log.serviceAccountToken.deletedAt && (
                            <span className="text-neutral-500 font-normal">(Deleted)</span>
                          )}

                          {!log.serviceAccountToken.deletedAt && (
                            <Link
                              href={`/${organisation!.name}/access/service-accounts/${log.serviceAccount?.id}`}
                              className="font-sans"
                            >
                              <Button variant="outline">
                                Manage tokens <FaArrowRight />
                              </Button>
                            </Link>
                          )}
                        </div>
                      </LogField>
                    )}

                    <LogField label="IP address"> {log.ipAddress}</LogField>

                    <LogField label="User agent">
                      <span
                        className="truncate max-w-full md:max-w-xs inline-block align-bottom"
                        title={log.userAgent ?? undefined}
                      >
                        {log.userAgent}
                      </span>
                    </LogField>

                    <LogField label="Event ID">
                      <span className="break-all">{log.id}</span>
                    </LogField>

                    <LogField label="Timestamp">{verboseTimeStamp()}</LogField>

                    {isFetch && (
                      <div className="md:col-span-3">
                        <LogField label="Secrets">
                          <FetchedSecrets log={log} />
                        </LogField>
                      </div>
                    )}

                    {!isFetch && (log.secret || log.path) && (
                      <div className="flex justify-end md:col-span-3">
                        <Button variant="outline">
                          <Link
                            className="flex items-center gap-2"
                            href={appSecretsUrl(team, appId, {
                              envId: log.environment.id,
                              path: (log.secret ? log.secret.path : log.path) ?? '/',
                              secretId: log.secret?.id,
                            })}
                          >
                            View this secret
                            <FaExternalLinkAlt />
                          </Link>
                        </Button>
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

  const SkeletonRow = (props: { rows: number }) => {
    const SKELETON_BASE = 'bg-neutral-300 dark:bg-neutral-700 animate-pulse'

    return (
      <>
        {[...Array(props.rows)].map((_, n) => (
          <tr
            key={n}
            className="py-4 border-b border-neutral-500/20 transition duration-300 ease-in-out"
          >
            <td className="px-1.5 md:px-6 py-2 border-l border-l-transparent">
              <FaChevronRight className="text-neutral-300 dark:text-neutral-700 animate-pulse text-xs" />
            </td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2">
              <div className="flex items-center gap-1.5 md:gap-2 text-xs text-neutral-500">
                <div className="shrink-0 rounded-full flex items-center justify-center size-5 bg-neutral-400/30" />
                <div className={`${SKELETON_BASE} h-3.5 w-12 md:w-32 rounded-md`} />
              </div>
            </td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2">
              <div className="flex items-center gap-2 -ml-1">
                <span className="h-1.5 w-1.5 rounded-full bg-neutral-400 shrink-0" />
                <div className={`${SKELETON_BASE} h-3.5 w-28 rounded-md`} />
              </div>
            </td>
            <td className="hidden md:table-cell whitespace-nowrap px-6 py-2 font-mono">
              <div className={`${SKELETON_BASE} h-3.5 w-24 rounded-md`} />
            </td>
            <td className="hidden md:table-cell whitespace-nowrap px-6 py-2 font-mono">
              <div className={`${SKELETON_BASE} h-3.5 w-32 rounded-md`} />
            </td>
            <td className="whitespace-nowrap px-2 md:px-6 py-2 font-medium capitalize">
              <div className={`${SKELETON_BASE} h-3.5 w-14 md:w-20 rounded-md`} />
            </td>
          </tr>
        ))}
      </>
    )
  }

  const clearFilters = () => {
    setEventTypes([])
    setSelectedUser(null)
    setSelectedAccount(null)
    setDateRange(null)
    setQueryStart(LOGS_START_DATE)
    setQueryEnd(getCurrentTimeStamp())
    setSelectedEnvironment(null)
  }

  const hasActiveFilters =
    eventTypes.length > 0 ||
    selectedUser !== null ||
    selectedAccount !== null ||
    dateRange !== null ||
    selectedEnvironment !== null

  const filterCategoryTitleStyle =
    'text-[11px] font-semibold text-neutral-500 tracking-widest uppercase'

  function formatTimestampForInput(ts: number): string {
    const date = new Date(ts)
    const pad = (n: number) => n.toString().padStart(2, '0')

    const year = date.getFullYear()
    const month = pad(date.getMonth() + 1) // months are 0-indexed
    const day = pad(date.getDate())
    const hours = pad(date.getHours())
    const minutes = pad(date.getMinutes())

    return `${year}-${month}-${day}T${hours}:${minutes}`
  }

  const COUNT_ACCURACY_THRESHOLD = 10000

  return (
    <>
      {userCanReadLogs ? (
        <div className="w-full text-black dark:text-white flex flex-col">
          <div className="flex w-full justify-between p-4 sticky top-0 z-5 bg-neutral-200 dark:bg-neutral-900">
            <span className="text-neutral-500 font-light text-base">
              <span>{totalCount >= COUNT_ACCURACY_THRESHOLD ? '~' : ''}</span>
              {totalCount !== undefined && <Count from={0} to={totalCount} />}{' '}
              <span>{totalCount === 1 ? 'event' : 'events'}</span>
            </span>

            <div className="flex items-center gap-2">
              {/* Filter popover */}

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

                        {/* Identity (User or Service account) filter */}
                        <div className="space-y-2">
                          <div className={filterCategoryTitleStyle}>Account</div>
                          <Combobox
                            value={selectedUser || (selectedAccount as any)}
                            by="id"
                            onChange={(val) => {
                              if (!val) {
                                setSelectedUser(null)
                                setSelectedAccount(null)
                                return
                              }

                              if ('fullName' in val || 'email' in val) {
                                setSelectedUser(val as OrganisationMemberType)
                                setSelectedAccount(null)
                              } else {
                                setSelectedAccount(val as ServiceAccountType)
                                setSelectedUser(null)
                              }
                            }}
                          >
                            {({ open }) => (
                              <>
                                <div className="relative">
                                  <Combobox.Input
                                    className="w-full bg-neutral-200 dark:bg-neutral-800 rounded-md p-2 text-sm"
                                    onChange={(e) => setAccountQuery(e.target.value)}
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
                                      {[...memberOptions, ...accountOptions]
                                        .filter((item) => {
                                          if (!accountQuery) return true
                                          const q = accountQuery.toLowerCase()
                                          if ('name' in item) {
                                            return item.name.toLowerCase().includes(q)
                                          }
                                          return (
                                            (item.fullName || '').toLowerCase().includes(q) ||
                                            (item.email || '').toLowerCase().includes(q)
                                          )
                                        })
                                        .map((item) => (
                                          <Combobox.Option key={item.id} value={item} as={Fragment}>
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

                        {/* Environment filter */}
                        <div className="space-y-2">
                          <div className={filterCategoryTitleStyle}>Environment</div>
                          <Combobox
                            value={selectedEnvironment}
                            by="id"
                            onChange={(env) => setSelectedEnvironment(env)}
                          >
                            {({ open }) => (
                              <>
                                <div className="relative">
                                  <Combobox.Input
                                    className="w-full bg-neutral-200 dark:bg-neutral-800 rounded-md p-2 text-sm"
                                    onChange={(e) => setEnvQuery(e.target.value)}
                                    displayValue={(env: EnvironmentType | null) => env?.name || ''}
                                    placeholder="Search environments"
                                  />
                                  <Combobox.Button className="absolute inset-y-0 right-2 flex items-center">
                                    <FaChevronDown className="text-neutral-500" />
                                  </Combobox.Button>
                                </div>
                                {open && (
                                  <Combobox.Options as={Fragment}>
                                    <div className="absolute z-10 mt-1 w-full max-h-60 overflow-y-auto bg-neutral-200 dark:bg-neutral-800 rounded-md p-2 shadow-xl space-y-1">
                                      {envOptions
                                        .filter((env) => {
                                          if (!envQuery) return true
                                          const q = envQuery.toLowerCase()

                                          return env.name.toLowerCase().includes(q)
                                        })
                                        .map((env) => (
                                          <Combobox.Option key={env.id} value={env} as={Fragment}>
                                            {({ active, selected }) => (
                                              <div
                                                className={clsx(
                                                  'flex items-center justify-between gap-2 px-2 py-1 rounded-md cursor-pointer text-xs',
                                                  active && 'bg-neutral-300 dark:bg-neutral-700'
                                                )}
                                              >
                                                {env.name}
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
          <div className="w-full overflow-x-auto md:overflow-visible">
            <table className="table-fixed w-full text-left text-sm">
            {/* sticky is md+ only: below md the overflow-x-auto wrapper is the scrollport,
                so the offset would permanently shift the thead down over the first rows */}
            <thead className="border-b-2 border-neutral-500/20 md:sticky md:top-[58px] z-1 bg-neutral-200/50 dark:bg-neutral-900/60 backdrop-blur-lg md:shadow-xl">
              {/* Below md only Account / Event / Time render — the event cell shows
                  the secret path/key; full details are in the expanded row */}
              <tr className="text-gray-500 uppercase text-2xs tracking-wider">
                <th className="w-6 md:w-10"></th>
                <th className="px-2 py-2 md:px-6 md:py-4 w-24 md:w-auto">Account</th>
                <th className="px-2 py-2 md:px-6 md:py-4">Event</th>
                <th className="hidden md:table-cell px-6 py-4">Environment</th>
                <th className="hidden md:table-cell px-6 py-4">Secret</th>
                <th className="px-2 py-2 md:px-6 md:py-4 w-28 md:w-auto">Time</th>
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
                  <LogRow log={log} />
                </Fragment>
              ))}

              {loading && <SkeletonRow rows={DEFAULT_PAGE_SIZE} />}

              <tr className="h-40">
                <td colSpan={tableColSpan} ref={loglistEndRef}>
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
          subtitle="You don't have the permissions required to view Logs in this app."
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
