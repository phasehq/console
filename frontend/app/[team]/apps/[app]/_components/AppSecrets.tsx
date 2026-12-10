'use client'

import { BulkProcessSecrets } from '@/graphql/mutations/environments/bulkProcessSecrets.gql'
import { CreateNewSecretFolder } from '@/graphql/mutations/environments/createFolder.gql'
import { UpdateSecretFolderOp } from '@/graphql/mutations/environments/updateFolder.gql'
import { DeleteFolder } from '@/graphql/mutations/environments/deleteFolder.gql'
import {
  CreateEnvironmentDialog,
  CreateEnvironmentDialogHandle,
} from '@/components/environments/CreateEnvironmentDialog'
import { DeletedEnvironmentDialog } from '@/components/environments/DeletedEnvironmentDialog'
import { DeletedEnvironments } from '@/components/environments/DeletedEnvironments'
import { useDeletedEnvironments } from '@/hooks/useDeletedEnvironments'
import { LogSecretReads } from '@/graphql/mutations/environments/readSecret.gql'
import { UpdateEnvOrder } from '@/graphql/mutations/environments/updateEnvironmentOrder.gql'
import { GetAppSyncStatus } from '@/graphql/queries/syncing/getAppSyncStatus.gql'
import { GetAppEnvironments } from '@/graphql/queries/secrets/getAppEnvironments.gql'
import { GetDeletedEnvironments } from '@/graphql/queries/secrets/getDeletedEnvironments.gql'
import { GetAppDetail } from '@/graphql/queries/getAppDetail.gql'
import { GetRotatingSecrets } from '@/graphql/queries/secrets/rotation/getRotatingSecrets.gql'
import { GetRotationCloneSpec } from '@/graphql/queries/secrets/rotation/getRotationCloneSpec.gql'
import { GetDynamicSecretCloneSpec } from '@/graphql/queries/secrets/dynamic/getDynamicCloneSpec.gql'
import { useLazyQuery, useMutation, useQuery } from '@apollo/client'
import {
  CSSProperties,
  ReactElement,
  ReactNode,
  useCallback,
  useContext,
  useDeferredValue,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import {
  ApiOrganisationPlanChoices,
  ApiSecretTypeChoices,
  EnvironmentSyncType,
  EnvironmentType,
  RotatingSecretType,
  SecretInput,
  SecretTagType,
  SecretType,
} from '@/apollo/graphql'
import { KeyringContext } from '@/contexts/keyringContext'
import { organisationContext } from '@/contexts/organisationContext'
import { BsListColumnsReverse } from 'react-icons/bs'
import { MdPassword, MdSearchOff } from 'react-icons/md'
import {
  FaBan,
  FaEye,
  FaEyeSlash,
  FaFolderPlus,
  FaLink,
  FaPlus,
  FaSearch,
  FaTimesCircle,
} from 'react-icons/fa'
import { FaArrowsRotate, FaBolt, FaCircle, FaXmark } from 'react-icons/fa6'
import { TbColumnInsertRight, TbDownload } from 'react-icons/tb'
import clsx from 'clsx'
import { toast } from 'react-toastify'
import { Button } from '@/components/common/Button'
import { LogoComponent } from '@/components/common/logos/types'
import { SplitButton } from '@/components/common/SplitButton'
import { Input } from '@/components/common/Input'
import GenericDialog from '@/components/common/GenericDialog'
import { EmptyState } from '@/components/common/EmptyState'
import MultiEnvImportDialog, {
  ImportDialogHandle,
} from '@/components/environments/secrets/import/MultiEnvImportDialog'
import { EnvFileDropHint } from '@/components/environments/secrets/import/EnvFileDropHint'
import SortMenu from '@/components/environments/secrets/SortMenu'
import FilterMenu from '@/components/environments/secrets/FilterMenu'
import { PathBreadcrumbs } from '@/components/environments/secrets/PathBreadcrumbs'
import {
  DeployPreviewDialog,
  DeployPreviewHandle,
  SecretChange,
  useSecretChanges,
} from '@/components/environments/secrets/DeployPreview'
import {
  DeployControls,
  DeployControlsProps,
  DiscardChangesDialog,
  DiscardDialogHandle,
  LeaveDialogHandle,
  LeaveWithChangesDialog,
  useDeployRun,
} from '@/components/environments/secrets/DeployControls'
import { BrokenReferencesDialog } from '@/components/secrets/BrokenReferencesDialog'
import { SecretReferenceContext } from '@/contexts/secretReferenceContext'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { useFileDrop } from '@/hooks/useFileDrop'
import { useOrgSecretKeys } from '@/hooks/useOrgSecretKeys'
import { useWarnIfUnsavedChanges } from '@/hooks/warnUnsavedChanges'
import {
  digest,
  encryptAsymmetric,
  decryptAsymmetric,
  getUserKxPrivateKey,
  getUserKxPublicKey,
  arraysEqual,
} from '@/utils/crypto'
import { areTagsAreSame } from '@/utils/tags'
import {
  exportToEnvFile,
  getSavedSort,
  isReservedFolderName,
  normalizeKey,
  saveSort,
  SortOption,
  sortAppSecrets,
  SecretFilter,
  EMPTY_SECRET_FILTER,
  filterIsActive,
  appSecretMatchesFilter,
  showDynamicUnderFilter,
  collectAppSecretTags,
  parseSecretSearch,
  appSecretMatchesSearch,
  dynamicSearchText,
  dynamicMatchesSearch,
  hasRegularOnlyFacet,
  FOLDER_NAME_REGEX,
} from '@/utils/secrets'
import {
  alignServerRows,
  appSecretRowIsEdited,
  carryRowKeys,
  DeployedChanges,
  deployReferenceErrors,
  referenceKeysOf,
  dirtyEnvIds,
  duplicateKeyRowIds,
  flattenAppSecrets,
  folderFullPath,
  groupRotatingRows,
  ImportEnvOptions,
  mergeAppSecretsUpdate,
  mergeImportedRows,
  moveAppSecretRows,
  parentPath,
  readBackDeploy,
  repeatedKeyToFix,
  searchedFolders,
  selectionExport,
  selectionTraits,
  sharedComment,
  sharedTags,
  sharedValueType,
  restoreAppSecretEntries,
  revertAppSecretEntries,
  rotationSourceByEnv,
  RowListItem,
  snapshotHasDeploy,
  staleAppSecretEntries,
} from '@/utils/appSecrets'
import { appFolderRoute } from '@/utils/appLinks'
import { EnvContents } from '@/utils/environmentClone'
import { buildSyncPathOptions } from '@/utils/syncing/paths'
import { ReferenceContext, ReferenceValidationError } from '@/utils/secretReferences'
import {
  AppDynamicSecret,
  appSecretsCacheKey,
  ProcessedAppSecrets,
  useAppSecrets,
} from '../_hooks/useAppSecrets'
import { AppFolder, AppSecret } from '../types'
import { AppSecretRow } from './AppSecretRow'
import { AppDynamicSecretKeyRow } from './AppDynamicSecretKeyRow'
import { AppFolderRow } from './AppFolderRow'
import { DeleteAppFolderDialog, FolderInEnv, FolderTarget } from './DeleteAppFolderDialog'
import { EditAppFolderDialog } from './EditAppFolderDialog'
import { envColumnId, keyColumnId, useColumnWidths } from '../_hooks/useColumnWidths'
import { AppSecretGroup, GroupKind, GroupSetUpRequest } from './AppSecretGroup'
import { PlanLabel } from '@/components/settings/organisation/PlanLabel'
import { UpsellDialog } from '@/components/settings/organisation/UpsellDialog'
import { envColor } from '@/utils/environment'
import {
  CreateRotatingSecretDialog,
  CreateRotatingSecretInitialState,
} from '@/ee/components/secrets/rotation/CreateRotatingSecretDialog'
import {
  CreateDynamicSecretDialog,
  CreateDynamicSecretInitialState,
} from '@/ee/components/secrets/dynamic/CreateDynamicSecretDialog'
import { ManageRotatingSecretDialog } from '@/ee/components/secrets/rotation/ManageRotatingSecretDialog'
import { DynamicSecretActions, RotationStatusCell } from './GroupCells'
import { AppSecretsSkeleton } from './AppSecretsSkeleton'
import { EnvironmentsMenu } from './EnvironmentsMenu'
import { SecretWithFlags } from './EnvValueCell'
import { useEnvSelection, filterEnvSelection, loadedEnvSelection } from './EnvSelectionProvider'
import { RowSelection, SecretsGridHeader } from './SecretsGridHeader'
import { GridScrollControls } from './GridScrollControls'
import { GridBody } from './GridBody'
import { SelectionBar, SmoothWidth } from './SelectionBar'
import { MoveToFolderDialog, MoveToFolderDialogHandle } from './MoveToFolderDialog'
import { useSecretsCache } from './SecretsCacheProvider'
import {
  GRID_TABLE,
  GridColumn,
  MORE_TABS_COLUMN_REM,
  NEW_ENV_BUTTON_REM,
  NEW_ENV_COLUMN_REM,
  NEW_ENV_COLUMN_UPSELL_REM,
  PHONE_MAX,
  SLIM_COLUMN_WIDTH,
  TRAILING_REM,
  clampColumnPx,
  columnsSignature,
  gridLayout,
  rowGutterRem,
  withDeletedColumns,
} from './gridColumns'
import {
  GRID_SHAPE_ROWS,
  GridShape,
  defaultGridShape,
  readGridShape,
  readOpenFolders,
  writeGridShape,
  writeOpenFolders,
} from './gridShape'

const NO_DIRTY_ENVS = new Set<string>()
const NO_ROW_KEYS: ReadonlyMap<string, string> = new Map()
const NO_ROWS: ReadonlySet<string> = new Set()
const NO_ENVS: ReadonlySet<string> = new Set()
// After a deploy the saved secrets are read again before the editor is handed back. How long that
// read may take before another is sent, and the pause before one that failed is (ms)
const READ_ANSWERS_WITHIN = 20000
const READ_RETRY_AFTER = 3000
const DEPLOYED_UNREAD =
  "Your changes are deployed. Editing is paused until the page can load them. Reload if this doesn't clear."

/** Viewport width and root font size, which the grid's column widths are computed from */
const useViewportMetrics = () => {
  // A fixed first value keeps the server render and hydration in agreement
  const [metrics, setMetrics] = useState({ width: 1440, rootFontPx: 16 })
  // Measured before the first paint, so no frame is laid out for the wrong width
  useLayoutEffect(() => {
    let frame = 0
    const measure = () =>
      setMetrics({
        width: window.innerWidth,
        rootFontPx: parseFloat(getComputedStyle(document.documentElement).fontSize) || 16,
      })
    const onResize = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    }
    measure()
    window.addEventListener('resize', onResize)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', onResize)
    }
  }, [])
  return metrics
}

/** A row with its values in the editable envs staged for delete, or restored; null when nothing is left of a new row */
const withDeleteStaged = (
  row: AppSecret,
  serverRow: AppSecret | undefined,
  editable: ReadonlySet<string>,
  staged: boolean
): AppSecret | null => {
  const envs = row.envs.map((entry) => {
    if (!entry.secret || !editable.has(entry.env.id!)) return entry
    // Never-deployed values can't be restored, so they're dropped outright
    if (!entryFor(serverRow, entry.env.id!)?.secret) return { ...entry, secret: null }
    return { ...entry, secret: { ...entry.secret, stagedForDelete: staged } }
  })
  return !serverRow && envs.every((entry) => entry.secret === null) ? null : { ...row, envs }
}

const entryFor = (row: AppSecret | undefined, envId: string) =>
  row?.envs.find((entry) => entry.env.id === envId)

/** A row of the New menu: lit across the menu's width, its label starting after the icon */
const NewMenuItem = ({
  icon,
  onClick,
  children,
}: {
  icon: LogoComponent
  onClick: () => void
  children: ReactNode
}) => (
  <Button variant="menu" classString="w-full" icon={icon} onClick={onClick}>
    <span className="flex flex-1 items-center gap-2">{children}</span>
  </Button>
)

type CachedRow = { deps: unknown[]; element: ReactElement }

const sameItems = (a: unknown[], b: unknown[]) =>
  a.length === b.length && a.every((item, i) => Object.is(item, b[i]))

/** One rendered line of the folder tree */
type TreeItem =
  | { kind: 'folder'; folder: AppFolder; fullPath: string; depth: number; expanded: boolean }
  | (RowListItem & { depth: number })
  | {
      kind: 'dynamicGroup'
      appDynamicSecret: AppDynamicSecret
      depth: number
    }

// One tree level indents 1rem, about two key characters wide
const INDENT_CHARS = 2

const groupBy = <T,>(items: T[], keyOf: (item: T) => string) => {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const key = keyOf(item)
    const group = groups.get(key)
    if (group) group.push(item)
    else groups.set(key, [item])
  }
  return groups
}

/** Only the given envs' entries — what search and filters consider */
const projectRow = (row: AppSecret, envIds: Set<string>): AppSecret => ({
  ...row,
  envs: row.envs.filter((entry) => envIds.has(entry.env.id!)),
})

const newEnvSecret = (
  environment: EnvironmentType,
  key: string,
  path: string,
  fields: Partial<SecretType> = {}
): SecretType => ({
  id: `new-${crypto.randomUUID()}`,
  updatedAt: null,
  version: 1,
  key,
  value: '',
  tags: [],
  comment: '',
  path,
  type: ApiSecretTypeChoices.Secret,
  environment,
  ...fields,
})

/**
 * The app's secrets editor: one grid with a column per shown environment, edited
 * side by side. Hidden envs take no room. Every edit applies to the shown envs only.
 */
export const AppSecrets = ({
  team,
  app,
  pathSegments = [],
}: {
  team: string
  app: string
  pathSegments?: string[]
}) => {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  const { keyring } = useContext(KeyringContext)
  const searchParams = useSearchParams()

  // Folder path shared by every env column via the route
  const secretPath = pathSegments.length > 0 ? `/${pathSegments.join('/')}` : '/'
  const basePath = `/${team}/apps/${app}`
  const pathSuffix = secretPath === '/' ? '' : secretPath

  // Computed once here and passed down — useAppPermissions runs a GetTeams query
  // and JSON-parses role policies per call, far too heavy for every row and cell
  const { hasPermission } = useAppPermissions(app)
  const userCanReadEnvironments = hasPermission('Environments', 'read', true)
  const userCanCreateEnvironments = hasPermission('Environments', 'create', true)
  const userCanDeleteEnvironments = hasPermission('Environments', 'delete', true)
  const userCanUpdateEnvironments = hasPermission('Environments', 'update', true)
  const userCanReadSecrets = hasPermission('Secrets', 'read', true)
  const userCanCreateSecrets = hasPermission('Secrets', 'create', true)
  const userCanUpdateSecrets = hasPermission('Secrets', 'update', true)
  const userCanDeleteSecrets = hasPermission('Secrets', 'delete', true)
  const userCanCreateLockbox = hasPermission('Lockbox', 'create', true)
  const userCanReadSyncs = hasPermission('Integrations', 'read', true)
  const userCanCreateRotation = hasPermission('RotatingSecrets', 'create', true)

  const { data: appDetail } = useQuery(GetAppDetail, {
    variables: { organisationId: organisation?.id, appId: app },
    skip: !organisation,
  })
  const appName: string | undefined = appDetail?.apps?.[0]?.name

  // Server snapshot and editable copy, both holding every env. Seeded from the
  // decrypted cache so a remount paints rows straight away.
  const secretsCache = useSecretsCache()
  const cachedSnapshot = () =>
    (secretsCache.get(appSecretsCacheKey(app)) as ProcessedAppSecrets | undefined)
      ?.appSecrets ?? []
  const [serverAppSecrets, setServerAppSecrets] = useState<AppSecret[]>(cachedSnapshot)
  const [clientAppSecrets, setClientAppSecrets] = useState<AppSecret[]>(() => serverAppSecrets)

  // Envs whose values are shown; "Reveal all" is every checked env
  const [revealedEnvIds, setRevealedEnvIds] = useState<ReadonlySet<string>>(NO_ENVS)
  // Rows whose values are shown, from the selection's own reveal
  const [revealedRowIds, setRevealedRowIds] = useState<ReadonlySet<string>>(NO_ROWS)
  const [searchQuery, setSearchQuery] = useState<string>('')
  // A key left empty is marked once a deploy has been refused for it, not while it is being typed
  const [emptyKeysMarked, setEmptyKeysMarked] = useState(false)

  // Expanded folders by full path; while searching, folders holding matches open on their own
  const [expandedFolders, setExpandedFolders] = useState<Set<string>>(() => new Set())
  const toggleFolder = useCallback((fullPath: string) => {
    setExpandedFolders((prev) => {
      const next = new Set(prev)
      if (!next.delete(fullPath)) next.add(fullPath)
      return next
    })
  }, [])

  const [sort, _setSort] = useState<SortOption>(() => getSavedSort() ?? '-created')
  const setSort = useCallback((option: SortOption) => {
    _setSort(option)
    saveSort(option)
  }, [])

  // Filter menu state — intentionally not persisted, so it resets each visit.
  const [filter, setFilter] = useState<SecretFilter>(EMPTY_SECRET_FILTER)

  const [bulkProcessSecrets, { loading: bulkUpdatePending }] = useMutation(BulkProcessSecrets)
  const [readSecrets] = useMutation(LogSecretReads)
  // One mutation for every cell's reveal logging, instead of one hook per cell
  const logSecretReads = useCallback(
    (ids: string[]) => {
      readSecrets({ variables: { ids } })
    },
    [readSecrets]
  )
  const [updateEnvOrder] = useMutation(UpdateEnvOrder)
  const [createFolder, { loading: createFolderPending }] = useMutation(CreateNewSecretFolder)
  const [updateFolder] = useMutation(UpdateSecretFolderOp)
  const [deleteFolder] = useMutation(DeleteFolder)

  const [isLoading, setIsLoading] = useState(false)
  const savingAndFetching = bulkUpdatePending || isLoading

  const importDialogRef = useRef<ImportDialogHandle>(null)
  const refWarningDialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const newFolderDialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const envPickerRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const [newGroupKind, setNewGroupKind] = useState<GroupKind>('rotation')
  const upsellDialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const [upsellPlan, setUpsellPlan] = useState(ApiOrganisationPlanChoices.En)
  const [refWarnings, setRefWarnings] = useState<ReferenceValidationError[]>([])
  // Tells whoever waits on a deploy held at that warning how it was answered
  const refDecisionRef = useRef<((deployed: boolean) => void) | null>(null)

  // Staged deletes are flags on the client copy; this is the list a deploy sends
  const secretsToDelete = useMemo(
    () =>
      clientAppSecrets.flatMap((row) =>
        row.envs
          .filter((entry) => (entry.secret as SecretWithFlags | null)?.stagedForDelete)
          .map((entry) => entry.secret!.id)
      ),
    [clientAppSecrets]
  )

  // The snapshot itself, unless a partly discarded rename has split a key into two rows
  const alignedServerRows = useMemo(
    () => alignServerRows(serverAppSecrets, clientAppSecrets),
    [serverAppSecrets, clientAppSecrets]
  )

  // Content-keyed so the header and the selection lock only update when the set changes
  const dirtyKey = useMemo(
    () =>
      clientAppSecrets === serverAppSecrets
        ? ''
        : [...dirtyEnvIds(alignedServerRows, clientAppSecrets)].sort().join(','),
    [clientAppSecrets, serverAppSecrets, alignedServerRows]
  )
  const dirtyEnvSet = useMemo(
    () => (dirtyKey ? new Set(dirtyKey.split(',')) : NO_DIRTY_ENVS),
    [dirtyKey]
  )
  const unsavedChanges = dirtyEnvSet.size > 0
  // A deploy that is saved but not read back yet: its rows are still the staged ones, with nothing
  // left to lose by leaving
  const [deploySaved, setDeploySaved] = useState(false)
  // ...and whose read has failed at least once, which the controls then say
  const [deployUnread, setDeployUnread] = useState(false)
  // Leaving with undeployed changes asks in the app (the deploy preview), not the browser
  const leaveDialogRef = useRef<LeaveDialogHandle>(null)
  useWarnIfUnsavedChanges(unsavedChanges && !deploySaved, (leave) =>
    leaveDialogRef.current?.open(leave)
  )
  // Aborted when the page is left, for a deploy still waiting to be read back
  const leftRef = useRef<AbortController | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    leftRef.current = controller
    return () => controller.abort()
  }, [])

  const {
    selectedEnvIds,
    toggleEnv,
    soloEnv,
    restoreCount,
    showAllEnvs,
    startOnOneEnv,
    withEnvSelection,
  } = useEnvSelection()

  const router = useRouter()
  // Like a link to another folder: with undeployed changes it asks first
  const goToPath = (path: string) => {
    const go = () => router.push(withEnvSelection(`${basePath}${appFolderRoute(path)}`))
    if (unsavedChanges && !deploySaved) leaveDialogRef.current?.open(go)
    else go()
  }

  const {
    environments,
    appSecrets,
    appFolders,
    appDynamicSecrets,
    pendingEnvIds,
    fetching,
    failed: loadFailed,
    refetch,
    readSaved,
  } = useAppSecrets(app, userCanReadSecrets, unsavedChanges ? 0 : 10000, selectedEnvIds)

  // Open folders are kept in this browser by id, never by name, and reopened once folders load
  const foldersReopenedRef = useRef(false)
  useLayoutEffect(() => {
    if (appFolders.length === 0) return
    const idsOf = (folder: AppFolder) => folder.envs.flatMap((entry) => entry.folder?.id ?? [])
    if (foldersReopenedRef.current) {
      const open = appFolders.filter((folder) => expandedFolders.has(folderFullPath(folder)))
      return writeOpenFolders(app, open.flatMap(idsOf))
    }
    foldersReopenedRef.current = true
    const ids = readOpenFolders(app)
    const open = appFolders.filter((folder) => idsOf(folder).some((id) => ids.has(id)))
    if (open.length > 0) setExpandedFolders(new Set(open.map(folderFullPath)))
  }, [app, appFolders, expandedFolders])

  // Optimistic column order — renders instantly while the mutation + refetch confirm
  const [envOrderOverride, setEnvOrderOverride] = useState<string[] | null>(null)
  const orderedEnvironments = useMemo(() => {
    if (!envOrderOverride) return environments
    const pos = new Map(envOrderOverride.map((id, i) => [id, i]))
    return [...environments].sort(
      (a, b) =>
        (pos.get(a.id) ?? Number.MAX_SAFE_INTEGER) - (pos.get(b.id) ?? Number.MAX_SAFE_INTEGER)
    )
  }, [environments, envOrderOverride])

  // Drop the override once the server-confirmed order matches it
  useEffect(() => {
    if (!envOrderOverride) return
    if (arraysEqual(environments.map((env) => env.id), envOrderOverride)) setEnvOrderOverride(null)
  }, [environments, envOrderOverride])

  const checkedEnvironments = useMemo(
    () => loadedEnvSelection(orderedEnvironments, selectedEnvIds, pendingEnvIds),
    [orderedEnvironments, selectedEnvIds, pendingEnvIds]
  )
  // A .env file dropped on the editor opens the import dialog on it
  const fileDrop = useFileDrop((file) => {
    // The deploy's snapshot replaces the rows, and would take an import staged meanwhile with it
    if (savingAndFetching) toast.info('Drop the file again once the deploy has finished.')
    else importDialogRef.current?.importFile(file)
  }, checkedEnvironments.length > 0)
  const checkedKey = checkedEnvironments.map((env) => env.id).join(',')
  const checkedSet = useMemo(() => new Set(checkedKey ? checkedKey.split(',') : []), [checkedKey])

  const allEnvIdsKey = orderedEnvironments.map((env) => env.id).join(',')
  const allEnvIds = useMemo(() => (allEnvIdsKey ? allEnvIdsKey.split(',') : []), [allEnvIdsKey])

  // A phone starts on one env, judged once as the envs first load: the others page sideways
  // once shown again
  const startedRef = useRef(false)
  useEffect(() => {
    if (startedRef.current || allEnvIds.length === 0) return
    startedRef.current = true
    if (window.innerWidth < PHONE_MAX) startOnOneEnv(allEnvIds)
  }, [allEnvIds, startOnOneEnv])

  // An env that is scheduled for deletion keeps a slim column where it stood, to restore it from
  const deletedEnvs = useDeletedEnvironments(app, userCanReadEnvironments)
  const [openDeletedId, setOpenDeletedId] = useState<string | null>(null)
  const openDeleted =
    (openDeletedId && deletedEnvs.environments.find((env) => env.id === openDeletedId)) || null

  // Content-keyed: every data publish brings fresh env objects, and rows reference-compare this.
  // Hidden envs take no room; a shown env still decrypting keeps a slim place until it can be edited
  const columnsDraft: GridColumn[] = withDeletedColumns(
    filterEnvSelection(orderedEnvironments, selectedEnvIds).map((env) => ({
      env,
      checked: checkedSet.has(env.id),
      pending: pendingEnvIds.includes(env.id),
    })),
    deletedEnvs.environments
  )
  const columnsKey = columnsSignature(columnsDraft)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const columns = useMemo(() => columnsDraft, [columnsKey])
  // With one env shown, its header says how many envs a click on its name brings back
  const shownEnvIds = columns.filter((column) => !column.deleted).map((column) => column.env.id)
  const isolatedRestoreCount =
    shownEnvIds.length === 1 ? restoreCount(shownEnvIds[0], allEnvIds) : 0
  const viewport = useViewportMetrics()
  const gridScrollerRef = useRef<HTMLDivElement>(null)

  const serverAppSecretsById = useMemo(
    () => new Map(alignedServerRows.map((row) => [row.id, row])),
    [alignedServerRows]
  )

  // Read by the edit handlers so they stay stable across renders
  const editableEnvIdsRef = useRef(checkedSet)
  const environmentsRef = useRef(environments)
  const serverByIdRef = useRef(serverAppSecretsById)
  const serverRowsRef = useRef(serverAppSecrets)
  const clientRowsRef = useRef(clientAppSecrets)
  const unsavedChangesRef = useRef(unsavedChanges)
  useEffect(() => {
    editableEnvIdsRef.current = checkedSet
  }, [checkedSet])
  useEffect(() => {
    environmentsRef.current = environments
  }, [environments])
  useEffect(() => {
    serverByIdRef.current = serverAppSecretsById
  }, [serverAppSecretsById])
  useEffect(() => {
    serverRowsRef.current = serverAppSecrets
  }, [serverAppSecrets])
  useEffect(() => {
    clientRowsRef.current = clientAppSecrets
  }, [clientAppSecrets])
  useEffect(() => {
    unsavedChangesRef.current = unsavedChanges
  }, [unsavedChanges])

  // New server snapshots replace both copies, or — with unsaved edits — the
  // edits are rebased onto them (e.g. hidden envs finishing their background decrypt)
  const serverSnapshotRef = useRef(serverAppSecrets)
  // Set by a deploy until a snapshot shows it: that one replaces the client copy outright
  const deployedRef = useRef<DeployedChanges | null>(null)
  // Called when that snapshot lands, for the deploy that is waiting on it
  const deployLandedRef = useRef<(() => void) | null>(null)
  // Deployed rows keep the React key of the row they replace, so its tints fade out instead of snapping
  const [carriedRowKeys, setCarriedRowKeys] = useState<ReadonlyMap<string, string>>(NO_ROW_KEYS)
  // The rows a deploy left, read after it and decrypted: they take the place of the staged ones
  const landDeploy = useCallback((saved: AppSecret[]) => {
    deployedRef.current = null
    deployLandedRef.current?.()
    deployLandedRef.current = null
    setCarriedRowKeys((carried) =>
      carryRowKeys(clientRowsRef.current, saved, (id) => carried.get(id) ?? id)
    )
    serverSnapshotRef.current = saved
    setServerAppSecrets(saved)
    setClientAppSecrets(saved)
  }, [])
  useEffect(() => {
    const prevServer = serverSnapshotRef.current
    serverSnapshotRef.current = appSecrets
    if (deployedRef.current !== null && snapshotHasDeploy(appSecrets, deployedRef.current))
      return landDeploy(appSecrets)
    if (!unsavedChangesRef.current) {
      setServerAppSecrets(appSecrets)
      setClientAppSecrets(appSecrets)
      return
    }
    setServerAppSecrets(appSecrets)
    setClientAppSecrets((prev) =>
      mergeAppSecretsUpdate(
        alignServerRows(prevServer, prev),
        prev,
        alignServerRows(appSecrets, prev),
        environments
      )
    )
  }, [appSecrets, environments, landDeploy])

  // Fetch and decrypt all org secret keys for cross-app reference autocomplete/validation
  const { orgApps: allOrgApps, known: orgAppsKnown } = useOrgSecretKeys()

  // What a reference into one of this app's envs can point at, read from the rows a deploy is
  // checked against as they are when asked: new keys count, ones staged for deletion don't.
  // An env that is still decrypting has no rows to answer from
  const pendingEnvIdsRef = useRef(pendingEnvIds)
  useEffect(() => {
    pendingEnvIdsRef.current = pendingEnvIds
  }, [pendingEnvIds])
  const referenceKeysIn = useCallback(
    (envId: string) =>
      pendingEnvIdsRef.current.includes(envId)
        ? undefined
        : referenceKeysOf(clientRowsRef.current, envId),
    []
  )

  const secretKeysFingerprint = clientAppSecrets.map((s) => s.key).join('\0')
  const deletedKeysFingerprint = secretsToDelete.join('\0')
  const referenceContext: ReferenceContext = useMemo(() => {
    // By id: another app may have this one's name
    const currentAppData = allOrgApps.find((a) => a.id === app)
    // A name two apps share resolves to neither, so those apps are not offered
    const timesNamed = new Map<string, number>()
    for (const { name } of allOrgApps)
      timesNamed.set(name.toLowerCase(), (timesNamed.get(name.toLowerCase()) ?? 0) + 1)

    // Keys at the current folder: rows now span every folder of the app
    const keysIn = (envId: string) =>
      clientAppSecrets
        .filter((row) => (row.path ?? '/') === secretPath && entryFor(row, envId)?.secret)
        .map((row) => row.key)
        .filter((key) => key !== '')

    // Org-wide key data covers the hidden envs; the checked ones use the client copy
    const envSecretKeys: Record<string, string[]> = { ...(currentAppData?.envSecretKeys ?? {}) }
    for (const env of checkedEnvironments) envSecretKeys[env.name.toLowerCase()] = keysIn(env.id)

    const envIds: Record<string, string> = {}
    for (const env of environments) envIds[env.name.toLowerCase()] = env.id

    return {
      teamSlug: team,
      appId: app,
      // A single checked env scopes local references like the old single-env view
      envId: checkedEnvironments.length === 1 ? checkedEnvironments[0].id : undefined,
      envIds,
      secretIdLookup: currentAppData?.secretIdLookup ?? {},
      secretKeys: [...new Set(checkedEnvironments.flatMap((env) => keysIn(env.id)))],
      envSecretKeys,
      envRootKeys: currentAppData?.envRootKeys ?? {},
      envNames: environments.map((env) => env.name),
      folderPaths: appFolders.map((f) => `${f.path}/${f.name}`.replace(/^\/+/, '')),
      folderSecretKeys: currentAppData?.folderKeys ?? {},
      envFolderKeys: currentAppData?.envFolderKeys ?? {},
      // Exclude the current app from cross-app suggestions
      orgApps: allOrgApps.filter((a) => a.id !== app && timesNamed.get(a.name.toLowerCase()) === 1),
      orgAppsKnown,
      appName,
      ambiguousAppNames: Array.from(timesNamed)
        .filter(([, times]) => times > 1)
        .map(([name]) => name),
      keysOf: referenceKeysIn,
      deletedKeys: clientAppSecrets
        .filter((row) =>
          row.envs.some((entry) => (entry.secret as SecretWithFlags | null)?.stagedForDelete)
        )
        .map((row) => row.key),
    }
    // Keyed on the key fingerprint: value keystrokes must not churn the context,
    // which re-renders every cell that reads it
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [secretKeysFingerprint, deletedKeysFingerprint, checkedEnvironments, environments, appFolders, allOrgApps, orgAppsKnown, appName, app, referenceKeysIn])

  // Cells only read the reference data while autocompleting, so they get one stable object
  // that reads the latest copy: a new context value would re-render every cell (thousands
  // in a big app) on each keystroke of a key rename
  const referenceContextRef = useRef(referenceContext)
  referenceContextRef.current = referenceContext
  const liveReferenceContext = useMemo(
    () =>
      new Proxy({} as ReferenceContext, {
        get: (_, field) => referenceContextRef.current[field as keyof ReferenceContext],
      }),
    []
  )

  // ---- Edit handlers (stable; scoped to the checked envs) ----

  const handleUpdateSecretKey = useCallback((id: string, key: string) => {
    const editable = editableEnvIdsRef.current
    setClientAppSecrets((prev) =>
      prev.map((row) =>
        row.id !== id
          ? row
          : {
              ...row,
              key,
              envs: row.envs.map((entry) =>
                entry.secret && editable.has(entry.env.id!)
                  ? { ...entry, secret: { ...entry.secret, key } }
                  : entry
              ),
            }
      )
    )
  }, [])

  const updateCheckedEntries = useCallback(
    (id: string, update: (secret: SecretType, envId: string) => SecretType) => {
      const editable = editableEnvIdsRef.current
      setClientAppSecrets((prev) =>
        prev.map((row) =>
          row.id !== id
            ? row
            : {
                ...row,
                envs: row.envs.map((entry) =>
                  entry.secret && editable.has(entry.env.id!)
                    ? { ...entry, secret: update(entry.secret, entry.env.id!) }
                    : entry
                ),
              }
        )
      )
    },
    []
  )

  const handleUpdateSecretType = useCallback(
    (id: string, type: ApiSecretTypeChoices) => {
      const serverRow = serverByIdRef.current.get(id)
      updateCheckedEntries(id, (secret, envId) =>
        // A saved sealed value can never change type
        entryFor(serverRow, envId)?.secret?.type === ApiSecretTypeChoices.Sealed
          ? secret
          : { ...secret, type }
      )
    },
    [updateCheckedEntries]
  )

  const handleUpdateValueType = useCallback(
    (id: string, envId: string, type: ApiSecretTypeChoices) => {
      // A saved sealed value can never change type
      const saved = entryFor(serverByIdRef.current.get(id), envId)?.secret
      if (saved?.type === ApiSecretTypeChoices.Sealed) return
      setClientAppSecrets((prev) =>
        prev.map((row) =>
          row.id !== id
            ? row
            : {
                ...row,
                envs: row.envs.map((entry) =>
                  entry.env.id === envId && entry.secret
                    ? { ...entry, secret: { ...entry.secret, type } }
                    : entry
                ),
              }
        )
      )
    },
    []
  )

  // Each env's value has its own tags and comment: a value's menu sets one env's, the key's menu
  // those of the envs shown
  const handleUpdateSecretTags = useCallback(
    (id: string, byEnv: Record<string, SecretTagType[]>) =>
      updateCheckedEntries(id, (secret, envId) =>
        envId in byEnv ? { ...secret, tags: byEnv[envId] } : secret
      ),
    [updateCheckedEntries]
  )

  const handleUpdateSecretComment = useCallback(
    (id: string, byEnv: Record<string, string>) =>
      updateCheckedEntries(id, (secret, envId) =>
        envId in byEnv ? { ...secret, comment: byEnv[envId] } : secret
      ),
    [updateCheckedEntries]
  )

  const handleUpdateSecretValue = useCallback((id: string, envId: string, value: string) => {
    setClientAppSecrets((prev) =>
      prev.map((row) =>
        row.id !== id
          ? row
          : {
              ...row,
              envs: row.envs.map((entry) =>
                entry.env.id === envId && entry.secret
                  ? { ...entry, secret: { ...entry.secret, value } }
                  : entry
              ),
            }
      )
    )
  }, [])

  const handleAddNewEnvValue = useCallback(
    (id: string, environment: EnvironmentType) => {
      setClientAppSecrets((prev) =>
        prev.map((row) => {
          if (row.id !== id) return row
          // Its type, tags and comment are those the key's other values share
          const secret = newEnvSecret(environment, row.key, row.path ?? secretPath, {
            type: sharedValueType(row),
            tags: sharedTags(row),
            comment: sharedComment(row),
          })
          return {
            ...row,
            envs: row.envs.map((entry) =>
              entry.env.id === environment.id ? { ...entry, secret } : entry
            ),
          }
        })
      )
    },
    [secretPath]
  )

  /** Toggles one env value's delete; a value that was never deployed is just dropped */
  const stageEnvValueForDelete = useCallback((id: string, environment: EnvironmentType) => {
    const serverRow = serverByIdRef.current.get(id)
    const onServer = Boolean(entryFor(serverRow, environment.id)?.secret)
    setClientAppSecrets((prev) => {
      const index = prev.findIndex((row) => row.id === id)
      if (index === -1) return prev
      const row = prev[index]
      const envs = row.envs.map((entry) => {
        if (entry.env.id !== environment.id || !entry.secret) return entry
        if (!onServer) return { ...entry, secret: null }
        const secret = entry.secret as SecretWithFlags
        return { ...entry, secret: { ...secret, stagedForDelete: !secret.stagedForDelete } }
      })
      const next = prev.slice()
      if (!serverRow && envs.every((entry) => entry.secret === null)) next.splice(index, 1)
      else next[index] = { ...row, envs }
      return next
    })
  }, [])

  /** Deletes (or restores) a key in every checked env */
  const handleStageClientSecretForDelete = useCallback((id: string) => {
    const editable = editableEnvIdsRef.current
    const serverRow = serverByIdRef.current.get(id)
    setClientAppSecrets((prev) => {
      const index = prev.findIndex((row) => row.id === id)
      if (index === -1) return prev
      const row = prev[index]

      const deployedEntries = row.envs.filter(
        (entry) =>
          entry.secret && editable.has(entry.env.id!) && entryFor(serverRow, entry.env.id!)?.secret
      )
      const restore =
        deployedEntries.length > 0 &&
        deployedEntries.every((entry) => (entry.secret as SecretWithFlags).stagedForDelete)

      const staged = withDeleteStaged(row, serverRow, editable, !restore)
      const next = prev.slice()
      if (staged) next[index] = staged
      else next.splice(index, 1)
      return next
    })
  }, [])

  const handleAddNewClientSecret = useCallback(
    (
      initialKey: string = '',
      type: ApiSecretTypeChoices = ApiSecretTypeChoices.Secret,
      value = '',
      path: string = secretPath
    ) => {
      const editable = editableEnvIdsRef.current
      setEmptyKeysMarked(false)
      setClientAppSecrets((prev) => [
        {
          id: crypto.randomUUID(),
          key: initialKey,
          path,
          // Created in the checked envs only — what you see is what you deploy
          envs: environmentsRef.current.map((env) => ({
            env,
            secret: editable.has(env.id) ? newEnvSecret(env, initialKey, path, { type, value }) : null,
          })),
        },
        ...prev,
      ])
    },
    [secretPath]
  )

  // "+" on a folder row: a new secret inside it, with the folder opened to show it
  const handleAddSecretIn = useCallback(
    (fullPath: string) => {
      setExpandedFolders((prev) => (prev.has(fullPath) ? prev : new Set(prev).add(fullPath)))
      handleAddNewClientSecret('', ApiSecretTypeChoices.Secret, '', fullPath)
    },
    [handleAddNewClientSecret]
  )

  const handleCreateSecretFromSearch = () => {
    handleAddNewClientSecret(normalizeKey(searchQuery))
    setSearchQuery('')
  }

  const bulkAddNewClientSecrets = useCallback(
    (imported: AppSecret[], options?: Record<string, ImportEnvOptions>) =>
      setClientAppSecrets((prev) =>
        mergeImportedRows(
          prev,
          imported,
          environmentsRef.current,
          secretPath,
          options,
          serverRowsRef.current
        )
      ),
    [secretPath]
  )

  const handleDiscardChanges = () => setClientAppSecrets(serverAppSecrets)

  // Hands back its own undo, which the review offers for as long as it stays open
  const handleDiscardSomeChanges = useCallback((changes: SecretChange[]) => {
    const ids = new Set(changes.map((change) => change.id))
    const match = (entry: AppSecret['envs'][number]) =>
      Boolean(entry.secret && ids.has(entry.secret.id))
    const discarded = staleAppSecretEntries(clientRowsRef.current, serverRowsRef.current, match)
    setClientAppSecrets((prev) => revertAppSecretEntries(prev, serverRowsRef.current, match))
    return () =>
      setClientAppSecrets((prev) => restoreAppSecretEntries(prev, serverRowsRef.current, discarded))
  }, [])

  // ---- Rows shown in the grid: a tree of the current folder ----

  const isUnderRoot = useCallback(
    (path: string) => secretPath === '/' || path === secretPath || path.startsWith(`${secretPath}/`),
    [secretPath]
  )

  // Rows with a value in a checked env (server or client), plus brand-new rows, in any folder
  const shownRows = useMemo(
    () =>
      clientAppSecrets.filter((row) => {
        const serverRow = serverAppSecretsById.get(row.id)
        if (!serverRow) return true
        return row.envs.some(
          (entry) =>
            checkedSet.has(entry.env.id!) &&
            (entry.secret !== null || Boolean(entryFor(serverRow, entry.env.id!)?.secret))
        )
      }),
    [clientAppSecrets, serverAppSecretsById, checkedSet]
  )
  const visibleRows = useMemo(
    () => shownRows.filter((row) => isUnderRoot(row.path ?? '/')),
    [shownRows, isUnderRoot]
  )

  const shownFolders = useMemo(
    () =>
      appFolders.filter((folder) =>
        folder.envs.some((entry) => checkedSet.has(entry.env.id!) && entry.folder)
      ),
    [appFolders, checkedSet]
  )
  const visibleFolders = useMemo(
    () => shownFolders.filter((folder) => isUnderRoot(folder.path)),
    [shownFolders, isUnderRoot]
  )

  // The root and every folder with what each holds, for jumping between them from the heading
  const pathOptions = useMemo(() => {
    const counts = new Map<string, number>()
    for (const row of shownRows) counts.set(row.path ?? '/', (counts.get(row.path ?? '/') ?? 0) + 1)
    return buildSyncPathOptions(shownFolders, counts)
  }, [shownRows, shownFolders])

  const visibleDynamicSecrets = useMemo(
    () =>
      appDynamicSecrets.filter(
        (ds) =>
          isUnderRoot(ds.path) &&
          ds.envs.some((entry) => checkedSet.has(entry.env.id) && entry.dynamicSecret)
      ),
    [appDynamicSecrets, checkedSet, isUnderRoot]
  )

  const parsedSearch = useMemo(() => parseSecretSearch(searchQuery), [searchQuery])
  // Any search text, qualifier or menu filter switches the tree to matches only
  const searching =
    filterIsActive(filter) ||
    parsedSearch.text.length > 0 ||
    hasRegularOnlyFacet(parsedSearch) ||
    parsedSearch.dynamic

  // Search and filters only consider the checked envs' values
  const matchingRows = useMemo(
    () =>
      visibleRows.filter((row) => {
        const projected = projectRow(row, checkedSet)
        return appSecretMatchesSearch(projected, parsedSearch) && appSecretMatchesFilter(projected, filter)
      }),
    [visibleRows, checkedSet, parsedSearch, filter]
  )

  const matchingDynamicSecrets = useMemo(
    () =>
      showDynamicUnderFilter(filter)
        ? visibleDynamicSecrets.filter((ds) =>
            dynamicMatchesSearch(
              // By the keys it maps too, as its rows show them
              dynamicSearchText(
                ds.name,
                ds.envs.flatMap(({ dynamicSecret }) =>
                  (dynamicSecret?.keyMap ?? []).map((k) => k?.keyName)
                )
              ),
              parsedSearch
            )
          )
        : [],
    [visibleDynamicSecrets, parsedSearch, filter]
  )

  const availableTags = useMemo(
    () => collectAppSecretTags(visibleRows.map((row) => projectRow(row, checkedSet))),
    [visibleRows, checkedSet]
  )

  // Keys the app's dynamic secrets map, per env and folder: a secret can't reuse one
  const dynamicKeySlots = useMemo(
    () =>
      appDynamicSecrets.flatMap((ds) =>
        ds.envs.flatMap(({ env, dynamicSecret }) =>
          (dynamicSecret?.keyMap ?? []).flatMap((k) =>
            k?.keyName
              ? [{ envId: env.id, path: dynamicSecret?.path || ds.path || '/', key: k.keyName }]
              : []
          )
        )
      ),
    [appDynamicSecrets]
  )
  const duplicateRowIds = useMemo(
    () => duplicateKeyRowIds(clientAppSecrets, dynamicKeySlots),
    [clientAppSecrets, dynamicKeySlots]
  )

  // Rotating-secret metadata across the app so we can render group headers.
  const { data: rotatingData, refetch: refetchRotating } = useQuery(GetRotatingSecrets, {
    variables: { orgId: organisation?.id, appId: app },
    skip: !organisation,
    fetchPolicy: 'cache-and-network',
    pollInterval: 30_000,
  })
  const rotatingSecretsById = useMemo(() => {
    const map = new Map<string, RotatingSecretType>()
    for (const rs of (rotatingData?.rotatingSecrets ?? []) as RotatingSecretType[]) {
      if (rs?.id) map.set(rs.id, rs)
    }
    return map
  }, [rotatingData])

  // `nonce` remounts the dialog so each open starts from its own prefill
  type SetUpDialog = { env: EnvironmentType; path: string; nonce: number } & (
    | { kind: 'rotation'; prefill: CreateRotatingSecretInitialState | null }
    | { kind: 'dynamic'; prefill: CreateDynamicSecretInitialState | null }
  )
  const [setUpDialog, setSetUpDialog] = useState<SetUpDialog | null>(null)
  const setUpDialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const [fetchRotationCloneSpec] = useLazyQuery(GetRotationCloneSpec, {
    fetchPolicy: 'network-only',
  })
  const [fetchDynamicCloneSpec] = useLazyQuery(GetDynamicSecretCloneSpec, {
    fetchPolicy: 'network-only',
  })
  const sseEnabled: boolean = Boolean(appDetail?.apps?.[0]?.sseEnabled)
  const setUpNonceRef = useRef(0)

  // The dialogs read SSE off the env; the grid's env query carries it app-wide
  const dialogEnvFor = useCallback(
    (envId: string) => {
      const env = environmentsRef.current.find((e) => e.id === envId)
      return env ? ({ ...env, app: { ...env.app, sseEnabled } } as EnvironmentType) : null
    },
    [sseEnabled]
  )

  const handleGroupSetUp = useCallback(
    async ({ kind, sourceId, path, envId }: GroupSetUpRequest) => {
      const dialogEnv = dialogEnvFor(envId)
      if (!dialogEnv) return
      const nonce = ++setUpNonceRef.current
      try {
        if (kind === 'rotation') {
          const { data } = await fetchRotationCloneSpec({
            variables: { sourceRotatingSecretId: sourceId },
          })
          const spec = data?.rotationCloneSpec
          if (!spec) throw new Error()
          if (nonce !== setUpNonceRef.current) return
          setSetUpDialog({
            kind,
            env: dialogEnv,
            path,
            nonce,
            prefill: {
              providerId: spec.provider,
              authenticationId: spec.authenticationId ?? null,
              config: (spec.config as Record<string, unknown>) ?? null,
              keyMap: (spec.keyMap ?? []).map((k: { id: string; keyName: string }) => ({
                id: k.id,
                keyName: k.keyName,
              })),
              name: spec.name ?? null,
              description: spec.description ?? null,
              rotationIntervalSeconds: spec.rotationIntervalSeconds ?? null,
              revocationDelaySeconds: spec.revocationDelaySeconds ?? null,
            },
          })
        } else {
          const { data } = await fetchDynamicCloneSpec({
            variables: { sourceDynamicSecretId: sourceId },
          })
          const spec = data?.dynamicSecretCloneSpec
          if (!spec) throw new Error()
          if (nonce !== setUpNonceRef.current) return
          setSetUpDialog({
            kind,
            env: dialogEnv,
            path,
            nonce,
            prefill: {
              providerId: spec.provider,
              authenticationId: spec.authenticationId ?? null,
              config: (spec.config as Record<string, unknown>) ?? null,
              keyMap: (spec.keyMap ?? []).flatMap((k: { id: string; keyName: string } | null) =>
                k ? [{ id: k.id, keyName: k.keyName }] : []
              ),
              name: spec.name ?? null,
              description: spec.description ?? null,
              defaultTtlSeconds: spec.defaultTtlSeconds ?? null,
              maxTtlSeconds: spec.maxTtlSeconds ?? null,
            },
          })
        }
      } catch {
        const noun = kind === 'rotation' ? 'rotating' : 'dynamic'
        toast.error(`Couldn't load the ${noun} secret to copy`)
      }
    },
    [fetchRotationCloneSpec, fetchDynamicCloneSpec, dialogEnvFor]
  )

  // A new rotating or dynamic secret in the folder being viewed
  const openNewGroupDialog = useCallback(
    (kind: GroupKind, envId: string) => {
      const env = dialogEnvFor(envId)
      if (!env) return
      const nonce = ++setUpNonceRef.current
      setSetUpDialog(
        kind === 'rotation'
          ? { kind, env, path: secretPath, prefill: null, nonce }
          : { kind, env, path: secretPath, prefill: null, nonce }
      )
    },
    [dialogEnvFor, secretPath]
  )

  useEffect(() => {
    if (setUpDialog) setUpDialogRef.current?.openModal()
  }, [setUpDialog])

  const [managedRotation, setManagedRotation] = useState<{ id: string; nonce: number } | null>(null)
  const manageRotationRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)
  const handleManageRotation = useCallback(
    (id: string) => setManagedRotation({ id, nonce: Date.now() }),
    []
  )
  useEffect(() => {
    if (managedRotation) manageRotationRef.current?.openModal()
  }, [managedRotation])
  const managedRotatingSecret = managedRotation
    ? rotatingSecretsById.get(managedRotation.id)
    : undefined

  // The tree in render order. Each folder level lists its subfolders (each followed by
  // its contents when expanded), then dynamic-secret groups, then secrets and rotating
  // groups in sort order. Row numbers restart in each folder.
  const treeItems = useMemo<TreeItem[]>(() => {
    const rows = searching ? matchingRows : visibleRows
    const dynamics = searching ? matchingDynamicSecrets : visibleDynamicSecrets

    let folders = visibleFolders
    let openPaths = expandedFolders
    if (searching) {
      // Folders on the way to a match (opened), plus folders whose name matches plain text
      const plainText =
        !filterIsActive(filter) && !hasRegularOnlyFacet(parsedSearch) && !parsedSearch.dynamic
      const found = searchedFolders(
        visibleFolders,
        [...rows.map((row) => row.path ?? '/'), ...dynamics.map((ds) => ds.path)],
        plainText ? parsedSearch.text : null,
        secretPath
      )
      folders = found.folders
      openPaths = new Set([...expandedFolders, ...found.open])
    }

    const foldersByParent = groupBy(folders, (folder) => folder.path)
    const rowsByPath = groupBy(rows, (row) => row.path ?? '/')
    const dynamicsByPath = groupBy(dynamics, (ds) => ds.path)

    const items: TreeItem[] = []
    const walk = (path: string, depth: number) => {
      const levelFolders = [...(foldersByParent.get(path) ?? [])].sort((a, b) =>
        a.name.localeCompare(b.name)
      )
      for (const folder of levelFolders) {
        const fullPath = folderFullPath(folder)
        const expanded = openPaths.has(fullPath)
        items.push({ kind: 'folder', folder, fullPath, depth, expanded })
        if (expanded) walk(fullPath, depth + 1)
      }

      for (const appDynamicSecret of dynamicsByPath.get(path) ?? [])
        items.push({ kind: 'dynamicGroup', appDynamicSecret, depth })

      // On every env's dates, so a key keeps its place as envs are switched
      const sorted = sortAppSecrets(rowsByPath.get(path) ?? [], sort, checkedSet)
      for (const item of groupRotatingRows(sorted, checkedSet)) items.push({ ...item, depth })
    }
    walk(secretPath, 0)
    return items
  }, [
    searching,
    matchingRows,
    visibleRows,
    matchingDynamicSecrets,
    visibleDynamicSecrets,
    visibleFolders,
    expandedFolders,
    secretPath,
    filter,
    parsedSearch,
    checkedSet,
    sort,
  ])

  // The key column fits the longest key or folder name on screen, indent included
  // ...and its secret rows' buttons: they start after the row's indent and show its tags
  const measured = useMemo(() => {
    let keys = 0
    let folders = 0
    let depth = 0
    let tags = 0
    // Rows are numbered within their folder, so the highest number is the fullest folder's
    const numbered = new Map<string, number>()
    const number = (path: string | undefined, rows: number) =>
      numbered.set(path ?? '/', (numbered.get(path ?? '/') ?? 0) + rows)
    const measureRow = (row: AppSecret, rowDepth: number) => {
      keys = Math.max(keys, row.key.length + rowDepth * INDENT_CHARS)
      depth = Math.max(depth, rowDepth)
      for (const entry of row.envs)
        if (checkedSet.has(entry.env.id!)) tags = Math.max(tags, entry.secret?.tags?.length ?? 0)
    }
    for (const item of treeItems) {
      const indent = item.depth * INDENT_CHARS
      if (item.kind === 'folder') folders = Math.max(folders, item.folder.name.length + indent)
      else if (item.kind === 'single') {
        measureRow(item.secret, item.depth)
        number(item.secret.path, 1)
      } else if (item.kind === 'group') {
        item.appSecrets.forEach((row) => measureRow(row, item.depth))
        number(item.appSecrets[0]?.path, item.appSecrets.length)
      } else {
        const { keyNames } = item.appDynamicSecret
        keyNames.forEach((name) => (keys = Math.max(keys, name.length + indent)))
        number(item.appDynamicSecret.path, keyNames.length)
      }
    }
    return {
      longestKeyChars: keys,
      longestFolderChars: folders,
      maxRowDepth: depth,
      maxTagCount: tags,
      maxRowNumber: Math.max(0, ...numbered.values()),
    }
  }, [treeItems, checkedSet])
  const { longestKeyChars, longestFolderChars, maxRowDepth, maxTagCount } = measured
  // The row-number gutter fits the longest number shown
  const gutterRem = rowGutterRem(measured.maxRowNumber)
  // Deferred: a new longest key widens the column at idle, not on every keystroke
  const deferredLongestKeyChars = useDeferredValue(longestKeyChars)
  // Column widths the user dragged: per env (hidden envs keep theirs), and this app's key column
  const { widths: columnWidths, setWidth: setColumnWidth } = useColumnWidths()
  const keyColumn = keyColumnId(app)
  const envAlone = checkedSet.size === 1

  // The last column is the new-environment action, wider when it carries a plan label
  const maxEnvsPerApp = organisation?.planDetail?.maxEnvsPerApp
  const newEnvPaywalled = Boolean(maxEnvsPerApp) && environments.length >= maxEnvsPerApp!
  const newEnvPlan =
    organisation?.plan === ApiOrganisationPlanChoices.Fr
      ? ApiOrganisationPlanChoices.Pr
      : ApiOrganisationPlanChoices.En
  // With several envs shown, the closed tabs fold into "+N more" in the trailing column, beside a
  // + for a new environment
  const foldsClosedTabs =
    shownEnvIds.length > 1 && orderedEnvironments.some((env) => !shownEnvIds.includes(env.id))
  const trailingRem = foldsClosedTabs
    ? MORE_TABS_COLUMN_REM + (userCanCreateEnvironments ? NEW_ENV_BUTTON_REM : 0)
    : !userCanCreateEnvironments
      ? TRAILING_REM
      : newEnvPaywalled
        ? NEW_ENV_COLUMN_UPSELL_REM
        : NEW_ENV_COLUMN_REM

  const layoutFor = (widths: Record<string, number>) =>
    gridLayout({
      checkedCount: checkedSet.size,
      slimCount: columns.length - checkedSet.size,
      viewportWidth: viewport.width,
      rootFontPx: viewport.rootFontPx,
      longestKeyChars: deferredLongestKeyChars,
      longestFolderChars,
      maxRowDepth,
      maxTagCount,
      gutterRem,
      customWidthsPx: checkedEnvironments.flatMap((env) => {
        const px = widths[envColumnId(env.id, envAlone)]
        return px !== undefined ? [px] : []
      }),
      customKeyPx: widths[keyColumn],
      trailingRem,
    })
  const layout = layoutFor(columnWidths)
  const layoutForRef = useRef(layoutFor)
  layoutForRef.current = layoutFor
  const columnWidthsRef = useRef(columnWidths)
  columnWidthsRef.current = columnWidths

  // While a header is dragged the table is resized directly — no render per pointer move.
  // null puts back the saved widths, for a drag that ends where it began
  const handleResizePreview = useCallback(
    (columnId: string, px: number | null) => {
      const table = gridScrollerRef.current?.querySelector('table')
      const col = table?.querySelector<HTMLTableColElement>(`col[data-col-id="${columnId}"]`)
      const keyCol = table?.querySelector<HTMLTableColElement>(`col[data-col-id="${keyColumn}"]`)
      if (!table || !col || !keyCol) return
      const widths = { ...columnWidthsRef.current }
      if (px !== null) widths[columnId] = px
      const preview = layoutForRef.current(widths)
      // The key column follows an env's drag too: a lone env's first one takes it off its percentage
      keyCol.style.width = preview.keyColumnWidth
      const own = widths[columnId]
      if (col !== keyCol) col.style.width = own !== undefined ? `${clampColumnPx(own)}px` : ''
      // On a phone a key drag resizes every env: each takes the room the key leaves
      if (preview.envColumnWidth)
        table
          .querySelectorAll<HTMLTableColElement>('col[data-checked]')
          .forEach((envCol) => (envCol.style.width = preview.envColumnWidth!))
      table.style.minWidth = preview.tableMinWidth
      table.style.width = preview.tableWidth
    },
    [keyColumn]
  )

  // Hovering a cell lights up its env's header (and, via CSS, its row's key): set on the DOM
  // directly so moving the pointer never re-renders the grid
  const hoveredHeaderRef = useRef<HTMLElement | null>(null)
  const markHoveredHeader = (th: HTMLElement | null) => {
    if (hoveredHeaderRef.current === th) return
    hoveredHeaderRef.current?.removeAttribute('data-hovered')
    th?.setAttribute('data-hovered', '')
    hoveredHeaderRef.current = th
  }
  const handleGridMouseOver = (e: React.MouseEvent<HTMLTableElement>) => {
    const cell = (e.target as HTMLElement).closest('td')
    const row = cell?.parentElement as HTMLTableRowElement | null | undefined
    const header = e.currentTarget.tHead?.rows[0]
    // Rows with spanning cells (group headers, the empty state) don't line up with the header
    const lined = cell && row && header && row.cells.length === header.cells.length
    const isEnvCell = lined && cell.cellIndex > 0 && cell.cellIndex < header.cells.length - 1
    markHoveredHeader(isEnvCell ? header.cells[cell.cellIndex] : null)
  }

  const newEnvironmentRef = useRef<CreateEnvironmentDialogHandle>(null)
  // What an env holds as deployed, for a new environment to copy; null while it's still decrypting
  const envContents = useCallback(
    (envId: string): EnvContents | null =>
      pendingEnvIds.includes(envId)
        ? null
        : {
            secrets: serverAppSecrets.flatMap((row) => entryFor(row, envId)?.secret ?? []),
            folders: appFolders.flatMap((folder) =>
              folder.envs.some((entry) => entry.env.id === envId && entry.folder)
                ? [{ name: folder.name, path: folder.path }]
                : []
            ),
          },
    [serverAppSecrets, appFolders, pendingEnvIds]
  )

  // ---- Selecting rows, to delete, move or copy several at once ----

  const [selectedRowIds, setSelectedRowIds] = useState<ReadonlySet<string>>(NO_ROWS)
  // In the order shown; a rotation's rows are left out, since it owns their value and folder
  const selectableIds = useMemo(
    () => treeItems.flatMap((item) => (item.kind === 'single' ? [item.secret.id] : [])),
    [treeItems]
  )
  const selectableIdsRef = useRef(selectableIds)
  useEffect(() => {
    selectableIdsRef.current = selectableIds
  }, [selectableIds])
  // Only rows on screen count: one a search or a folded folder hides drops out
  const selection = useMemo(
    () => selectableIds.filter((id) => selectedRowIds.has(id)),
    [selectableIds, selectedRowIds]
  )
  const selectedSet = useMemo(() => new Set(selection), [selection])
  const selecting = selection.length > 0

  const lastToggledRef = useRef<string | null>(null)
  const toggleRowSelected = useCallback((id: string, range: boolean) => {
    const order = selectableIdsRef.current
    const from = range && lastToggledRef.current ? order.indexOf(lastToggledRef.current) : -1
    const to = order.indexOf(id)
    lastToggledRef.current = id
    setSelectedRowIds((prev) => {
      const next = new Set(prev)
      if (from !== -1 && to !== -1)
        for (const between of order.slice(Math.min(from, to), Math.max(from, to) + 1))
          next.add(between)
      else if (!next.delete(id)) next.add(id)
      return next
    })
  }, [])
  const clearSelection = useCallback(() => setSelectedRowIds(NO_ROWS), [])

  const headerSelection = useMemo<RowSelection | undefined>(
    () =>
      selectableIds.length === 0
        ? undefined
        : {
            state:
              selection.length === 0
                ? 'none'
                : selection.length === selectableIds.length
                  ? 'all'
                  : 'some',
            onToggleAll: () =>
              setSelectedRowIds(selection.length === 0 ? new Set(selectableIds) : NO_ROWS),
          },
    [selectableIds, selection.length]
  )

  const handleDeleteSelected = () => {
    const editable = editableEnvIdsRef.current
    const serverById = serverByIdRef.current
    setClientAppSecrets((prev) =>
      prev.flatMap((row) =>
        selectedSet.has(row.id)
          ? (withDeleteStaged(row, serverById.get(row.id), editable, true) ?? [])
          : row
      )
    )
    clearSelection()
  }

  const moveDialogRef = useRef<MoveToFolderDialogHandle>(null)
  // Every folder by full path, with the envs that have it
  const folderEnvIds = useMemo(() => {
    const byPath = new Map<string, Set<string>>()
    for (const folder of appFolders) {
      const fullPath = folderFullPath(folder)
      const envIds = byPath.get(fullPath) ?? new Set<string>()
      for (const entry of folder.envs) if (entry.folder) envIds.add(entry.env.id!)
      byPath.set(fullPath, envIds)
    }
    return byPath
  }, [appFolders])
  const folderPaths = useMemo(() => [...folderEnvIds.keys()], [folderEnvIds])
  const handleMoveSelected = (path: string) => {
    setClientAppSecrets((prev) =>
      moveAppSecretRows(prev, serverRowsRef.current, selectedSet, path, editableEnvIdsRef.current)
    )
    // Open the way to where they went
    setExpandedFolders((prev) => {
      const next = new Set(prev)
      for (let p = path; p !== '/' && p !== secretPath; p = parentPath(p)) next.add(p)
      return next
    })
    clearSelection()
  }

  // The folders the selected rows are in now: the move dialog offers the others
  const selectedPaths = useMemo(
    () => [
      ...new Set(
        clientAppSecrets.filter((row) => selectedSet.has(row.id)).map((row) => row.path ?? '/')
      ),
    ],
    [clientAppSecrets, selectedSet]
  )

  // What the selected values in the shown envs have in common, for the bar's menus
  const selectionTraitsNow = useMemo(
    () => selectionTraits(clientAppSecrets, selectedSet, checkedSet),
    [clientAppSecrets, selectedSet, checkedSet]
  )

  const handleSetTypeSelected = (type: ApiSecretTypeChoices) => {
    selection.forEach((id) => handleUpdateSecretType(id, type))
    if (type === ApiSecretTypeChoices.Sealed) return
    const sealed = selection.filter((id) => {
      const serverRow = serverByIdRef.current.get(id)
      return checkedEnvironments.some(
        (env) => entryFor(serverRow, env.id)?.secret?.type === ApiSecretTypeChoices.Sealed
      )
    }).length
    if (sealed > 0)
      toast.info(
        sealed === 1
          ? '1 sealed secret keeps its type: it can’t be unsealed'
          : `${sealed} sealed secrets keep their type: they can’t be unsealed`
      )
  }

  const handleToggleTagSelected = (tag: SecretTagType, add: boolean) =>
    selection.forEach((id) =>
      updateCheckedEntries(id, (secret) => {
        const others = (secret.tags ?? []).filter((held) => held.id !== tag.id)
        return { ...secret, tags: add ? [...others, tag] : others }
      })
    )

  // As deployed, like an env's own export; values still to be deployed aren't in it
  const handleExportSelected = (envId: string) => {
    const env = environmentsRef.current.find((e) => e.id === envId)
    if (!env) return
    const { secrets, repeatedKey, readIds } = selectionExport(
      selection.map((rowId) => serverByIdRef.current.get(rowId)),
      envId
    )
    if (secrets.length === 0) {
      toast.info(`None of the selected secrets is deployed in ${env.name}`)
      return
    }
    // The selection can span folders, and a .env file holds a key once
    if (repeatedKey !== null) {
      toast.error(
        `${repeatedKey} is selected more than once, and a .env file holds a key once. Export one folder at a time.`
      )
      return
    }
    exportToEnvFile(secrets, appName ?? 'app', env.name, secretPath)
    if (readIds.length > 0) readSecrets({ variables: { ids: readIds } })
  }

  // A copy of one env, narrowed to the selected keys: the dialog asks which env's values
  const handleNewEnvironmentFromSelection = () =>
    newEnvironmentRef.current?.openModal({
      onlySecretIds: new Set(
        clientAppSecrets
          .filter((row) => selectedSet.has(row.id))
          .flatMap((row) => row.envs.flatMap((entry) => entry.secret?.id ?? []))
      ),
    })
  // Any cell of the new-environment column opens the dialog
  const handleGridClick = (e: React.MouseEvent<HTMLTableElement>) => {
    const target = e.target as HTMLElement
    if (target.closest('button, a, input, textarea')) return
    if (target.closest('[data-new-env-cell]')) newEnvironmentRef.current?.openModal()
  }

  // Polled faster while a deploy's syncs are running, so their progress shows promptly
  const [followSyncs, setFollowSyncs] = useState(false)
  const { data: syncsData, refetch: refetchSyncs } = useQuery(GetAppSyncStatus, {
    variables: { appId: app },
    skip: !userCanReadSyncs,
    pollInterval: followSyncs ? 2000 : unsavedChanges ? 0 : 5000,
  })
  const appSyncs = useMemo(
    () => (syncsData?.syncs ?? []) as EnvironmentSyncType[],
    [syncsData]
  )
  const deployRun = useDeployRun(appSyncs)
  useEffect(() => setFollowSyncs(deployRun.phase === 'syncing'), [deployRun.phase])

  // A sync sends only its own folder, so folder rows get their own map
  const syncsByEnvId = useMemo(() => {
    const byEnv = new Map<string, EnvironmentSyncType[]>()
    for (const sync of (syncsData?.syncs ?? []) as EnvironmentSyncType[]) {
      const envId = sync.environment?.id
      if (envId) byEnv.set(envId, [...(byEnv.get(envId) ?? []), sync])
    }
    return byEnv
  }, [syncsData])
  const folderSyncsByPath = useMemo(() => {
    const byPath = new Map<string, Map<string, EnvironmentSyncType[]>>()
    for (const [envId, syncs] of syncsByEnvId)
      for (const sync of syncs) {
        if (!sync.path || sync.path === '/') continue
        const byEnv = byPath.get(sync.path) ?? new Map<string, EnvironmentSyncType[]>()
        byEnv.set(envId, [...(byEnv.get(envId) ?? []), sync])
        byPath.set(sync.path, byEnv)
      }
    return byPath
  }, [syncsByEnvId])

  // ---- Deep links: ?secret=<id> scrolls to and flashes that value ----

  const secretToHighlight = searchParams?.get('secret') ?? null
  const [highlight, setHighlight] = useState<{ rowId: string; envId: string } | null>(null)
  const lastHighlightedRef = useRef<string | null>(null)
  const highlightTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => {
    // Polls re-run this effect, so the target is remembered to flash only once
    if (!secretToHighlight || lastHighlightedRef.current === secretToHighlight) return
    for (const row of alignedServerRows) {
      const entry = row.envs.find((e) => e.secret?.id === secretToHighlight)
      if (!entry) continue
      lastHighlightedRef.current = secretToHighlight
      setHighlight({ rowId: row.id, envId: entry.env.id! })
      clearTimeout(highlightTimerRef.current)
      highlightTimerRef.current = setTimeout(() => setHighlight(null), 2000)
      return
    }
  }, [secretToHighlight, alignedServerRows])
  useEffect(() => () => clearTimeout(highlightTimerRef.current), [])

  // ---- Env columns: selection, order, export ----

  const handleToggleEnv = useCallback((envId: string) => toggleEnv(envId, allEnvIds), [toggleEnv, allEnvIds])
  const handleSoloEnv = useCallback((envId: string) => soloEnv(envId, allEnvIds), [soloEnv, allEnvIds])

  const canReorderEnvs =
    organisation?.plan !== ApiOrganisationPlanChoices.Fr && userCanUpdateEnvironments
  const allowEnvReordering = canReorderEnvs && orderedEnvironments.length > 1

  const saveEnvOrder = useCallback(
    async (nextOrder: string[]) => {
      setEnvOrderOverride(nextOrder)
      try {
        await updateEnvOrder({
          variables: { appId: app, environmentOrder: nextOrder },
          refetchQueries: [
            { query: GetAppEnvironments, variables: { appId: app } },
            // One scheduled for deletion keeps its place, under a number that may have changed
            { query: GetDeletedEnvironments, variables: { appId: app } },
          ],
          awaitRefetchQueries: true,
        })
        // Unsaved edits survive: the refetch is rebased like any other snapshot
        await refetch()
      } catch (e) {
        setEnvOrderOverride(null)
        toast.error('Failed to update environment order')
      }
    },
    [app, updateEnvOrder, refetch]
  )

  const handleMoveEnv = useCallback(
    (envId: string, direction: 'left' | 'right') => {
      const from = allEnvIds.indexOf(envId)
      const to = direction === 'left' ? from - 1 : from + 1
      if (from === -1 || to < 0 || to >= allEnvIds.length) return
      const nextOrder = [...allEnvIds]
      ;[nextOrder[from], nextOrder[to]] = [nextOrder[to], nextOrder[from]]
      saveEnvOrder(nextOrder)
    },
    [allEnvIds, saveEnvOrder]
  )

  // A header dragged onto another env's header lands before or after it
  const handleDropEnv = useCallback(
    (envId: string, targetEnvId: string, after: boolean) => {
      const nextOrder = allEnvIds.filter((id) => id !== envId)
      const at = nextOrder.indexOf(targetEnvId)
      if (envId === targetEnvId || at === -1) return
      nextOrder.splice(after ? at + 1 : at, 0, envId)
      if (!arraysEqual(nextOrder, allEnvIds)) saveEnvOrder(nextOrder)
    },
    [allEnvIds, saveEnvOrder]
  )

  const handleExportEnv = useCallback(
    (envId: string) => {
      const env = environmentsRef.current.find((e) => e.id === envId)
      if (!env) return
      // The folder in view only: the snapshot holds every folder, and the file is named for this one
      const secrets = Array.from(serverByIdRef.current.values()).flatMap((row) => {
        const secret = (row.path ?? '/') === secretPath ? entryFor(row, envId)?.secret : null
        return secret ? [{ ...secret, key: secret.key || row.key }] : []
      })
      exportToEnvFile(secrets, appName ?? 'app', env.name, secretPath)
      // A sealed value never reaches the browser, so exporting its key reads nothing
      const ids = secrets
        .filter((secret) => secret.type !== ApiSecretTypeChoices.Sealed)
        .map((secret) => secret.id)
      if (ids.length > 0) readSecrets({ variables: { ids } })
    },
    [appName, secretPath, readSecrets]
  )

  const allRevealed =
    checkedEnvironments.length > 0 && checkedEnvironments.every((env) => revealedEnvIds.has(env.id))
  // A hidden env's cells are gone, and showing it again starts masked like any newly shown value
  useEffect(() => {
    setRevealedEnvIds((prev) => {
      const kept = [...prev].filter((id) => checkedSet.has(id))
      return kept.length === prev.size ? prev : new Set(kept)
    })
  }, [checkedSet])

  const treeItemsRef = useRef(treeItems)
  treeItemsRef.current = treeItems
  const revealedEnvIdsRef = useRef(revealedEnvIds)
  revealedEnvIdsRef.current = revealedEnvIds
  /** Shows these envs' values, logging a read of each saved value that comes into view */
  const revealEnvs = useCallback(
    (envIds: string[]) => {
      if (envIds.length === 0) return
      setRevealedEnvIds((prev) => new Set([...prev, ...envIds]))
      // Rows in a closed folder aren't on screen, and a sealed value never shows
      const ids = treeItemsRef.current
        .flatMap((item) =>
          item.kind === 'single' ? [item.secret] : item.kind === 'group' ? item.appSecrets : []
        )
        .flatMap((row) => {
          const saved = serverByIdRef.current.get(row.id)
          return envIds.flatMap((envId) => {
            const secret = entryFor(row, envId)?.secret && entryFor(saved, envId)?.secret
            return secret && secret.type !== ApiSecretTypeChoices.Sealed ? [secret.id] : []
          })
        })
      if (ids.length > 0) readSecrets({ variables: { ids } })
    },
    [readSecrets]
  )
  const toggleEnvReveal = useCallback(
    (envId: string) => {
      if (!revealedEnvIdsRef.current.has(envId)) return revealEnvs([envId])
      setRevealedEnvIds((prev) => new Set([...prev].filter((id) => id !== envId)))
    },
    [revealEnvs]
  )
  const toggleGlobalReveal = () => {
    if (allRevealed) {
      setRevealedRowIds(NO_ROWS)
      return setRevealedEnvIds(NO_ENVS)
    }
    revealEnvs(
      checkedEnvironments.filter((env) => !revealedEnvIds.has(env.id)).map((env) => env.id)
    )
  }

  // The selection's reveal: its rows' values in the shown envs, logging a read of each saved one
  const selectionRevealed = selection.length > 0 && selection.every((id) => revealedRowIds.has(id))
  const toggleSelectionReveal = () => {
    if (selectionRevealed)
      return setRevealedRowIds((prev) => new Set([...prev].filter((id) => !selectedSet.has(id))))
    setRevealedRowIds((prev) => new Set([...prev, ...selection]))
    const ids = clientAppSecrets
      .filter((row) => selectedSet.has(row.id))
      .flatMap((row) => {
        const saved = serverByIdRef.current.get(row.id)
        return checkedEnvironments.flatMap((env) => {
          const secret = entryFor(row, env.id)?.secret && entryFor(saved, env.id)?.secret
          return secret && secret.type !== ApiSecretTypeChoices.Sealed ? [secret.id] : []
        })
      })
    if (ids.length > 0) readSecrets({ variables: { ids } })
  }

  // ---- Deploy ----

  /**
   * Encrypts every new or modified value with its env's keys and sends one
   * bulk create/update/delete, for every env: a hidden one keeps its changes.
   */
  const handleBulkUpdateSecrets = async () => {
    const userKxKeys = {
      publicKey: await getUserKxPublicKey(keyring!.publicKey),
      privateKey: await getUserKxPrivateKey(keyring!.privateKey),
    }

    // One salt decrypt per env, and only for envs that actually have changes
    const saltByEnv = new Map<string, Promise<string>>()
    const saltFor = (env: EnvironmentType) => {
      let salt = saltByEnv.get(env.id)
      if (!salt) {
        salt = decryptAsymmetric(env.wrappedSalt!, userKxKeys.privateKey, userKxKeys.publicKey)
        saltByEnv.set(env.id, salt)
      }
      return salt
    }

    const serverSecretsById = new Map(flattenAppSecrets(serverAppSecrets).map((s) => [s.id, s]))
    const secretsToCreate: SecretInput[] = []
    const secretsToUpdate: SecretInput[] = []

    await Promise.all(
      flattenAppSecrets(clientAppSecrets).map(async (clientSecret) => {
        if ((clientSecret as SecretWithFlags).stagedForDelete) return
        const { id, key, value, comment, tags } = clientSecret
        const serverSecret = serverSecretsById.get(id)
        // An edited value whose saved copy has gone (deleted elsewhere) is written again, as the review lists it
        const isNewSecret = id.startsWith('new-') || !serverSecret

        const isModified =
          !isNewSecret &&
          serverSecret &&
          (serverSecret.key !== key ||
            (serverSecret.path || '/') !== (clientSecret.path || '/') ||
            serverSecret.value !== value ||
            serverSecret.type !== clientSecret.type ||
            (serverSecret.comment ?? '') !== (comment ?? '') ||
            !areTagsAreSame(serverSecret.tags ?? [], tags ?? []))
        if (!isNewSecret && !isModified) return

        const env = clientSecret.environment
        const [encryptedKey, encryptedValue, encryptedComment, keyDigest] = await Promise.all([
          encryptAsymmetric(key, env.identityKey),
          encryptAsymmetric(value, env.identityKey),
          encryptAsymmetric(comment || '', env.identityKey),
          saltFor(env).then((salt) => digest(key, salt)),
        ])

        const secretInput: SecretInput = {
          envId: env.id,
          path: clientSecret.path || secretPath,
          key: encryptedKey,
          keyDigest,
          value: encryptedValue,
          comment: encryptedComment,
          tags: (tags ?? []).map((tag) => tag.id),
          type: clientSecret.type?.toLowerCase() || 'secret',
        }

        if (isNewSecret) secretsToCreate.push(secretInput)
        else secretsToUpdate.push({ ...secretInput, id })
      })
    )

    if (secretsToCreate.length > 0 || secretsToUpdate.length > 0 || secretsToDelete.length > 0) {
      const { data, errors } = await bulkProcessSecrets({
        variables: { secretsToCreate, secretsToUpdate, secretsToDelete },
        refetchQueries: [{ query: GetAppSyncStatus, variables: { appId: app } }],
      })

      // Its new values come back with real ids, which a rebase would read as fresh edits
      let landed: Promise<void> | null = null
      if (!errors) {
        deployedRef.current = {
          createdIds: (data?.createSecrets?.secrets ?? []).map(
            (secret: { id: string }) => secret.id
          ),
          deletedIds: secretsToDelete,
          editedAt: new Map(
            secretsToUpdate.map(({ id }) => [id!, serverSecretsById.get(id!)?.updatedAt])
          ),
        }
        landed = new Promise((resolve) => (deployLandedRef.current = resolve))
      }
      if (!landed) await refetch()
      else {
        // Saved, but the rows on the page are from before it until they are read again. The editor
        // stays off for as long as that takes: an edit made on them would deploy their old values
        // back, and deploying again would send the creates twice
        setDeploySaved(true)
        let notice: ReturnType<typeof toast.info> | undefined
        try {
          const readBack = await readBackDeploy(readSaved, landed, {
            answersWithin: READ_ANSWERS_WITHIN,
            retryAfter: READ_RETRY_AFTER,
            onUnread: () => {
              setDeployUnread(true)
              notice = toast.info(DEPLOYED_UNREAD, { autoClose: false })
            },
            signal: leftRef.current?.signal,
          })
          // Read after the deploy, and decrypted: these rows replace the staged ones, whether
          // the deploy is in them or its rows were changed again elsewhere. Rows from before it
          // are never handed back, however long that takes: an edit would deploy their old values
          if (typeof readBack === 'object' && deployedRef.current) landDeploy(readBack.saved)
        } finally {
          if (notice !== undefined) toast.dismiss(notice)
          setDeployUnread(false)
          setDeploySaved(false)
        }
      }
    }
  }

  // The review's buttons stay clickable while their dialog closes: a second click joins the deploy under way
  const deployInFlightRef = useRef<Promise<void> | null>(null)
  const deployAndToast = () => {
    deployInFlightRef.current ??= (async () => {
      setIsLoading(true)
      deployRun.begin(dirtyEnvSet, secretChanges.changes.length)
      try {
        await handleBulkUpdateSecrets()
        // The syncs as the deploy left them: it has queued each one it runs
        if (userCanReadSyncs) await refetchSyncs().catch(() => {})
        deployRun.deployed()
      } catch (error) {
        deployRun.clear()
        throw error
      } finally {
        deployInFlightRef.current = null
        setIsLoading(false)
      }
    })()
    return deployInFlightRef.current
  }

  // Validation, then deploy
  const handleSaveChanges = async () => {
    const activeRows = clientAppSecrets.filter((row) =>
      row.envs.some((entry) => entry.secret && !(entry.secret as SecretWithFlags).stagedForDelete)
    )

    if (activeRows.some((row) => row.key === '')) {
      toast.error('Secret keys cannot be empty!')
      setEmptyKeysMarked(true)
      Array.from(
        gridScrollerRef.current?.querySelectorAll<HTMLInputElement>('td input:enabled') ?? []
      )
        .find((input) => input.value === '')
        ?.focus()
      return false
    }
    setEmptyKeysMarked(false)

    const repeated = repeatedKeyToFix(clientAppSecrets, alignedServerRows, dynamicKeySlots)
    if (repeated) {
      // It may be in a closed folder, so say where
      toast.error(`Secret keys cannot be repeated: ${repeated.key} in ${repeated.path}`)
      return false
    }

    // A sealed value is written once: one saved empty would stay empty until the secret is deleted
    const savedById = new Map(flattenAppSecrets(serverAppSecrets).map((saved) => [saved.id, saved]))
    const blankSealed = flattenAppSecrets(clientAppSecrets).filter(
      (secret) =>
        !(secret as SecretWithFlags).stagedForDelete &&
        secret.type === ApiSecretTypeChoices.Sealed &&
        secret.value === '' &&
        savedById.get(secret.id)?.type !== ApiSecretTypeChoices.Sealed
    )
    if (blankSealed.length > 0) {
      const [first] = blankSealed
      const sameKey = blankSealed.filter(
        (secret) => secret.key === first.key && (secret.path || '/') === (first.path || '/')
      )
      const where = sameKey.map((secret) => secret.environment.name).join(', ')
      const others = blankSealed.length - sameKey.length
      const more = others > 0 ? ` (and ${others} more)` : ''
      toast.error(
        `A sealed secret can't be saved without a value, as it can't be changed later: ${first.key} in ${where}${more}. Add a value there, or delete it.`
      )
      return false
    }

    // Hidden envs keep their changes, so the rows a deploy changes reach past the ones shown
    const refErrors = deployReferenceErrors(
      clientAppSecrets,
      alignedServerRows,
      new Set([...checkedSet, ...dirtyEnvSet]),
      referenceContext
    )
    if (refErrors.length > 0) {
      setRefWarnings(refErrors)
      refWarningDialogRef.current?.openModal()
      // Deploy and leave carries on from here once the warning is answered with a deploy
      refDecisionRef.current?.(false)
      return new Promise<boolean>((resolve) => (refDecisionRef.current = resolve))
    }

    await deployAndToast()
  }

  const handleSaveWithBrokenRefs = async () => {
    // Taken before the dialog closes, which answers anyone still waiting with "turned back"
    const decided = refDecisionRef.current
    refDecisionRef.current = null
    refWarningDialogRef.current?.closeModal()
    setRefWarnings([])
    try {
      await deployAndToast()
      decided?.(true)
    } catch (error) {
      decided?.(false)
      throw error
    }
  }

  // Flattened views of the app secrets, used for the deploy preview
  const flatClientSecrets = useMemo(() => flattenAppSecrets(clientAppSecrets), [clientAppSecrets])
  const flatServerSecrets = useMemo(() => flattenAppSecrets(serverAppSecrets), [serverAppSecrets])
  const secretChanges = useSecretChanges({
    clientSecrets: flatClientSecrets,
    serverSecrets: flatServerSecrets,
    secretsToDelete,
    showEnvironment: true,
    showPath: true,
  })
  const previewRef = useRef<DeployPreviewHandle>(null)
  const discardRef = useRef<DiscardDialogHandle>(null)
  const confirmDiscard = () => discardRef.current?.open()
  const deployControls: DeployControlsProps = {
    changes: secretChanges,
    dirty: unsavedChanges,
    deploying: savingAndFetching,
    unread: deployUnread,
    run: deployRun,
    syncs: userCanReadSyncs ? appSyncs : [],
    syncsByEnvId,
    environments: orderedEnvironments,
    manageSyncsHref: `/${team}/apps/${app}/syncing`,
    onReview: () => previewRef.current?.open(),
    onDiscard: confirmDiscard,
    onDeploy: handleSaveChanges,
    onDiscardChanges: handleDiscardSomeChanges,
  }

  // ---- Folders ----

  // "Add folder" in an env that's missing it; the server creates any missing parents
  const handleAddFolderIn = useCallback(
    async (folder: AppFolder, env: EnvironmentType) => {
      try {
        await createFolder({ variables: { envId: env.id, name: folder.name, path: folder.path } })
        toast.success(`Created ${folder.name} in ${env.name}`, { autoClose: 2000 })
        refetch()
      } catch {
        // The Apollo error link has already shown the error
      }
    },
    [createFolder, refetch]
  )

  // Deleting a folder removes it, and everything in it, from the envs picked in the dialog
  const [folderDeleteTarget, setFolderDeleteTarget] = useState<FolderTarget | null>(null)
  const [folderEditTarget, setFolderEditTarget] = useState<FolderTarget | null>(null)
  const folderDataRef = useRef({
    clientAppSecrets,
    serverAppSecretsById,
    appFolders,
    appDynamicSecrets,
    orderedEnvironments,
    checkedSet,
    pendingEnvIds,
  })
  folderDataRef.current = {
    clientAppSecrets,
    serverAppSecretsById,
    appFolders,
    appDynamicSecrets,
    orderedEnvironments,
    checkedSet,
    pendingEnvIds,
  }

  /** A folder as each env has it, for the dialogs that act on it across envs */
  const describeFolder = useCallback((folder: AppFolder, fullPath: string): FolderTarget => {
    const data = folderDataRef.current
    const inside = (path?: string | null) => {
      const p = path ?? '/'
      return p === fullPath || p.startsWith(`${fullPath}/`)
    }
    const envs: FolderInEnv[] = data.orderedEnvironments.flatMap((env) => {
      const folderInEnv = folder.envs.find((entry) => entry.env.id === env.id)?.folder
      if (!folderInEnv) return []
      const secretCount =
        [...data.serverAppSecretsById.values()].filter(
          (row) => inside(row.path) && entryFor(row, env.id)?.secret
        ).length +
        data.appDynamicSecrets.filter(
          (ds) =>
            inside(ds.path) && ds.envs.some((entry) => entry.env.id === env.id && entry.dynamicSecret)
        ).length
      const folderCount = data.appFolders.filter(
        (sub) => inside(sub.path) && sub.envs.some((entry) => entry.env.id === env.id && entry.folder)
      ).length
      return [
        {
          env,
          folderId: folderInEnv.id,
          secretCount,
          folderCount,
          shown: data.checkedSet.has(env.id),
          pending: data.pendingEnvIds.includes(env.id),
        },
      ]
    })
    // Still inside on the server until deployed, where deleting the folder would take it along
    const savedInside = new Set(
      flattenAppSecrets([...data.serverAppSecretsById.values()])
        .filter((secret) => inside(secret.path))
        .map((secret) => secret.id)
    )
    return {
      name: folder.name,
      fullPath,
      envs,
      hasUnsavedChanges:
        data.clientAppSecrets.some(
          (row) =>
            inside(row.path) && appSecretRowIsEdited(data.serverAppSecretsById.get(row.id), row)
        ) ||
        flattenAppSecrets(data.clientAppSecrets).some(
          (secret) => savedInside.has(secret.id) && !inside(secret.path)
        ),
    }
  }, [])
  const handleRequestDeleteFolder = useCallback(
    (folder: AppFolder, fullPath: string) => setFolderDeleteTarget(describeFolder(folder, fullPath)),
    [describeFolder]
  )
  const handleRequestEditFolder = useCallback(
    (folder: AppFolder, fullPath: string) => setFolderEditTarget(describeFolder(folder, fullPath)),
    [describeFolder]
  )

  // Renames or moves the folder in each env picked, straight away like a delete
  const handleEditFolders = async (folders: FolderInEnv[], name: string, parent: string) => {
    if (!folderEditTarget) return
    const { fullPath } = folderEditTarget
    const newFullPath = folderFullPath({ name, path: parent })
    const results = await Promise.allSettled(
      folders.map(({ folderId }) => updateFolder({ variables: { folderId, name, path: parent } }))
    )
    const done = results.filter((result) => result.status === 'fulfilled').length
    if (done > 0)
      toast.success(`${fullPath} is now ${newFullPath} in ${done} environment${done === 1 ? '' : 's'}`)
    if (done < folders.length)
      toast.error(`Couldn't change ${fullPath} in ${folders.length - done} environment(s)`)
    // What was open under the old path stays open under the new one
    setExpandedFolders(
      (prev) =>
        new Set(
          [...prev].map((path) =>
            path === fullPath || path.startsWith(`${fullPath}/`)
              ? newFullPath + path.slice(fullPath.length)
              : path
          )
        )
    )
    setFolderEditTarget(null)
    refetch()
  }

  const handleDeleteFolders = async (folders: FolderInEnv[]) => {
    if (!folderDeleteTarget) return
    const { name, fullPath } = folderDeleteTarget
    const results = await Promise.allSettled(
      folders.map(({ folderId }) => deleteFolder({ variables: { folderId } }))
    )
    const deleted = results.filter((result) => result.status === 'fulfilled').length
    if (deleted > 0)
      toast.success(`Deleted ${name} from ${deleted} environment${deleted === 1 ? '' : 's'}`)
    if (deleted < folders.length)
      toast.error(`Couldn't delete ${name} from ${folders.length - deleted} environment(s)`)
    setExpandedFolders(
      (prev) =>
        new Set([...prev].filter((path) => path !== fullPath && !path.startsWith(`${fullPath}/`)))
    )
    setFolderDeleteTarget(null)
    refetch()
  }

  const [newFolderName, setNewFolderName] = useState('')

  const handleUpdateNewFolderName = (name: string) => {
    if (FOLDER_NAME_REGEX.test(name)) setNewFolderName(name)
  }

  // Creates the folder at the current path in every checked env. Envs where it
  // already exists are skipped by the server-side unique check.
  const handleCreateFolder = async (e: { preventDefault: () => void }) => {
    e.preventDefault()

    if (isReservedFolderName(newFolderName, secretPath)) {
      toast.error(`"${newFolderName}" is a reserved name and cannot be used for root folders`)
      return
    }

    const results = await Promise.allSettled(
      checkedEnvironments.map((env) =>
        createFolder({ variables: { envId: env.id, name: newFolderName, path: secretPath } })
      )
    )

    if (results.some((result) => result.status === 'fulfilled')) {
      toast.success('Created new Folder', { autoClose: 2000 })
      setNewFolderName('')
      newFolderDialogRef.current?.closeModal()
      refetch()
    } else {
      toast.error('Failed to create the Folder')
    }
  }

  const checkedLabel =
    checkedEnvironments.length === 1
      ? checkedEnvironments[0].name
      : checkedEnvironments.length === orderedEnvironments.length
        ? 'all Environments'
        : `${checkedEnvironments.length} Environments`

  // Named for the envs asked for while none of them has loaded yet
  const titledEnvironments =
    checkedEnvironments.length > 0
      ? checkedEnvironments
      : filterEnvSelection(orderedEnvironments, selectedEnvIds)
  const viewTitle =
    titledEnvironments.length === 1
      ? titledEnvironments[0].name
      : titledEnvironments.length === orderedEnvironments.length
        ? 'All Environments'
        : `${titledEnvironments.length} of ${orderedEnvironments.length} Environments`

  const allowRotatingSecrets =
    organisation?.plan === ApiOrganisationPlanChoices.En ||
    organisation?.plan === ApiOrganisationPlanChoices.Pr
  const allowDynamicSecrets = organisation?.plan === ApiOrganisationPlanChoices.En

  // Straight into the dialog when one env is shown; otherwise ask which env first
  const handleNewGroup = (kind: GroupKind) => {
    if (!(kind === 'rotation' ? allowRotatingSecrets : allowDynamicSecrets)) {
      setUpsellPlan(kind === 'rotation' ? ApiOrganisationPlanChoices.Pr : ApiOrganisationPlanChoices.En)
      upsellDialogRef.current?.openModal()
      return
    }
    if (checkedEnvironments.length === 1) {
      openNewGroupDialog(kind, checkedEnvironments[0].id)
      return
    }
    setNewGroupKind(kind)
    envPickerRef.current?.openModal()
  }

  // Permissions come with the organisation; until then, assume the usual menu rather than swap it in late
  const offersNewSecret = userCanCreateSecrets || (fetching && !organisation)
  const renderNewSecretMenu = (label: ReactNode, classString?: string) =>
    offersNewSecret ? (
      <SplitButton
        variant="primary"
        aria-label="New Secret"
        classString={classString}
        onClick={() => handleAddNewClientSecret()}
        menuContent={
          <div className="flex w-max flex-col gap-0.5">
            {userCanCreateRotation && (
              <NewMenuItem icon={FaArrowsRotate} onClick={() => handleNewGroup('rotation')}>
                Rotating Secret
                {!allowRotatingSecrets && <PlanLabel plan={ApiOrganisationPlanChoices.Pr} />}
              </NewMenuItem>
            )}
            <NewMenuItem icon={FaBolt} onClick={() => handleNewGroup('dynamic')}>
              Dynamic Secret
              {!allowDynamicSecrets && <PlanLabel plan={ApiOrganisationPlanChoices.En} />}
            </NewMenuItem>
            <NewMenuItem
              icon={FaLink}
              onClick={() => handleAddNewClientSecret('', ApiSecretTypeChoices.Secret, '${')}
            >
              Reference a secret
            </NewMenuItem>
            <NewMenuItem
              icon={FaFolderPlus}
              onClick={() => newFolderDialogRef.current?.openModal()}
            >
              New Folder
            </NewMenuItem>
            {userCanCreateEnvironments && (
              <NewMenuItem
                icon={TbColumnInsertRight}
                onClick={() => newEnvironmentRef.current?.openModal()}
              >
                New Environment
                {newEnvPaywalled && <PlanLabel plan={newEnvPlan} />}
              </NewMenuItem>
            )}
            <NewMenuItem icon={TbDownload} onClick={() => importDialogRef.current?.openModal()}>
              Import secrets
            </NewMenuItem>
          </div>
        }
      >
        <FaPlus /> {label}
      </SplitButton>
    ) : null

  const selectionBar = selecting ? (
    <SelectionBar
      count={selection.length}
      onMove={userCanUpdateSecrets ? () => moveDialogRef.current?.openModal() : undefined}
      type={
        userCanUpdateSecrets
          ? { current: selectionTraitsNow.type, onSet: handleSetTypeSelected }
          : undefined
      }
      tags={
        userCanUpdateSecrets && organisation
          ? {
              orgId: organisation.id,
              stateOf: selectionTraitsNow.tagState,
              onToggle: handleToggleTagSelected,
            }
          : undefined
      }
      exportTo={{ environments: checkedEnvironments, onExport: handleExportSelected }}
      onNewEnvironment={userCanCreateEnvironments ? handleNewEnvironmentFromSelection : undefined}
      onDelete={userCanDeleteSecrets ? handleDeleteSelected : undefined}
      reveal={{ revealed: selectionRevealed, onToggle: toggleSelectionReveal }}
      onClear={clearSelection}
    />
  ) : null

  // Row elements are reused while nothing a row shows has changed: React skips a reused
  // element outright, so a keystroke re-renders one row instead of every row's props
  const rowElementsRef = useRef<{ shared: unknown[]; rows: Map<string, CachedRow> }>({
    shared: [],
    rows: new Map(),
  })

  const hasResults = treeItems.length > 0
  // Judged on the checked envs: hidden envs' secrets aren't in the grid
  const hasContent =
    visibleRows.length > 0 || visibleFolders.length > 0 || visibleDynamicSecrets.length > 0
  // A phone has no trailing column: a cell that spanned one would add it back
  const colSpan = columns.length + (viewport.width < PHONE_MAX ? 1 : 2)

  // Every env asked for is still decrypting (a link narrowed the grid to one of them): as on a
  // first load there is nothing of theirs to show yet. One that can't be decrypted: a failed load
  const selectionLoading =
    !fetching &&
    !loadFailed &&
    orderedEnvironments.length > 0 &&
    checkedEnvironments.length === 0 &&
    pendingEnvIds.length > 0
  // The first load, with nothing to show yet; without permission to read there is no load to wait for
  const loadingGrid =
    ((fetching && !hasContent) || selectionLoading) &&
    (!organisation || (userCanReadEnvironments && userCanReadSecrets))
  // Where the grid isn't shown there are no struck-out columns to restore an environment from:
  // the same environments as a list
  const scheduledEnvironments = deletedEnvs.environments.length > 0 && (
    <div className="mx-auto w-full max-w-2xl px-4 sm:px-6 lg:px-8">
      <DeletedEnvironments
        environments={deletedEnvs.environments}
        allowRestore={userCanDeleteEnvironments}
        restoringId={deletedEnvs.restoringId}
        onRestore={deletedEnvs.restore}
        onDeleteNow={deletedEnvs.deleteNow}
      />
    </div>
  )
  // Last visit's layout; unread until mounted, as the server render can't see this browser's storage
  const [savedShape, setSavedShape] = useState<GridShape | null | undefined>(undefined)
  useLayoutEffect(() => setSavedShape(readGridShape(app)), [app])
  const skeletonShape = savedShape ?? defaultGridShape(trailingRem)
  // The grid's own actions (+ Secret, the selection) show with the grid; an empty one offers them itself
  const showsGridActions = hasContent || (loadingGrid && skeletonShape.rows !== '')

  // This visit's layout, kept for the next: a fresh load opens at the root, its folders as left
  const shapeJson = useMemo(() => {
    if (fetching || orderedEnvironments.length === 0 || unsavedChanges) return null
    if (secretPath !== '/' || searching || filterIsActive(filter)) return null
    const shape: GridShape = {
      envs: columns.map(({ env, deleted }) => ({
        id: env.id,
        color: envColor(env),
        nameChars: env.name.length,
        ...(deleted ? { deleted: true as const } : {}),
      })),
      ...measured,
      trailingRem,
      rows: treeItems
        .map((item) =>
          item.kind === 'folder'
            ? 'f'
            : item.kind === 'dynamicGroup'
              ? 'g' + 'd'.repeat(item.appDynamicSecret.keyNames.length)
              : item.kind === 'group'
                ? 'g' + 'r'.repeat(item.appSecrets.length)
                : 's'
        )
        .join('')
        .slice(0, GRID_SHAPE_ROWS),
    }
    return JSON.stringify(shape)
  }, [
    fetching,
    orderedEnvironments,
    columns,
    unsavedChanges,
    secretPath,
    searching,
    filter,
    measured,
    trailingRem,
    treeItems,
  ])
  useEffect(() => {
    if (shapeJson) writeGridShape(app, shapeJson)
  }, [app, shapeJson])

  const renderSecretRows = () => {
    // Props every row shares; any change rebuilds every row element
    const shared = [
      columns,
      carriedRowKeys,
      selecting,
      toggleRowSelected,
      revealedEnvIds,
      userCanUpdateSecrets,
      userCanDeleteSecrets,
      userCanCreateLockbox,
      handleUpdateSecretKey,
      handleUpdateSecretType,
      handleUpdateSecretTags,
      handleUpdateSecretComment,
      handleUpdateSecretValue,
      handleAddNewEnvValue,
      stageEnvValueForDelete,
      handleStageClientSecretForDelete,
      handleToggleEnv,
      logSecretReads,
    ]
    const cache = rowElementsRef.current
    const previous = sameItems(shared, cache.shared) ? cache.rows : new Map<string, CachedRow>()
    const rows = new Map<string, CachedRow>()
    rowElementsRef.current = { shared, rows }

    // Row numbers count within each folder: expanding one doesn't renumber the rows around it
    const counters = new Map<string, number>()
    const nextIndex = (path: string | undefined) => {
      const key = path ?? '/'
      const index = counters.get(key) ?? 0
      counters.set(key, index + 1)
      return index
    }
    const renderRow = (appSecret: AppSecret, depth: number) => {
      const index = nextIndex(appSecret.path)
      const serverAppSecret = serverAppSecretsById.get(appSecret.id)
      const isDuplicate = duplicateRowIds.has(appSecret.id)
      const selected = selectedSet.has(appSecret.id)
      const highlightedEnvId = highlight?.rowId === appSecret.id ? highlight.envId : null
      const revealed = revealedRowIds.has(appSecret.id)
      const deps = [
        appSecret,
        serverAppSecret,
        depth,
        index,
        isDuplicate,
        selected,
        revealed,
        highlightedEnvId,
      ]

      const cached = previous.get(appSecret.id)
      const element =
        cached && sameItems(cached.deps, deps) ? (
          cached.element
        ) : (
          <AppSecretRow
            key={carriedRowKeys.get(appSecret.id) ?? appSecret.id}
            index={index}
            depth={depth}
            clientAppSecret={appSecret}
            serverAppSecret={serverAppSecret}
            columns={columns}
            isDuplicate={isDuplicate}
            selected={selected}
            selecting={selecting}
            toggleSelected={toggleRowSelected}
            revealedEnvIds={revealedEnvIds}
            revealed={revealed}
            highlightedEnvId={highlightedEnvId}
            canUpdateSecrets={userCanUpdateSecrets}
            canDeleteSecrets={userCanDeleteSecrets}
            canCreateLockbox={userCanCreateLockbox}
            updateKey={handleUpdateSecretKey}
            updateValueType={handleUpdateValueType}
            updateTags={handleUpdateSecretTags}
            updateComment={handleUpdateSecretComment}
            updateValue={handleUpdateSecretValue}
            addEnvValue={handleAddNewEnvValue}
            deleteEnvValue={stageEnvValueForDelete}
            deleteKey={handleStageClientSecretForDelete}
            logReads={logSecretReads}
          />
        )
      rows.set(appSecret.id, { deps, element })
      return element
    }

    return treeItems.map((item) => {
      if (item.kind === 'folder')
        return (
          <AppFolderRow
            key={`folder:${item.fullPath}`}
            appFolder={item.folder}
            fullPath={item.fullPath}
            depth={item.depth}
            expanded={item.expanded}
            onToggle={toggleFolder}
            href={withEnvSelection(`${basePath}${appFolderRoute(item.fullPath)}`)}
            columns={columns}
            addFolderIn={userCanCreateSecrets ? handleAddFolderIn : undefined}
            editFolder={userCanUpdateSecrets ? handleRequestEditFolder : undefined}
            deleteFolder={userCanDeleteSecrets ? handleRequestDeleteFolder : undefined}
            addSecretIn={userCanCreateSecrets ? handleAddSecretIn : undefined}
            syncsByEnv={folderSyncsByPath.get(item.fullPath)}
          />
        )
      if (item.kind === 'single') return renderRow(item.secret, item.depth)
      if (item.kind === 'dynamicGroup') {
        const { appDynamicSecret } = item
        const sourceByEnvId = new Map<string, string>()
        for (const e of appDynamicSecret.envs)
          if (e.dynamicSecret) sourceByEnvId.set(e.env.id, e.dynamicSecret.id)
        const headDs = appDynamicSecret.envs.find((e) => e.dynamicSecret !== null)?.dynamicSecret
        return (
          <AppSecretGroup
            key={`dgroup-${appDynamicSecret.id}`}
            kind="dynamic"
            groupId={`dynamic:${appDynamicSecret.id}`}
            icon={FaBolt}
            displayName={appDynamicSecret.name}
            providerId={headDs?.provider ?? null}
            path={appDynamicSecret.path}
            columns={columns}
            environments={orderedEnvironments}
            sourceByEnvId={sourceByEnvId}
            takenEnvIds={appDynamicSecret.otherKeysEnvIds}
            depth={item.depth}
            canSetUp={userCanCreateSecrets}
            onSetUp={handleGroupSetUp}
            renderPresent={(envId) => {
              const entry = appDynamicSecret.envs.find((e) => e.env.id === envId)!
              return (
                <DynamicSecretActions
                  secret={entry.dynamicSecret!}
                  environment={entry.env}
                  onChanged={refetch}
                />
              )
            }}
          >
            {appDynamicSecret.keyNames.map((keyName) => (
              <AppDynamicSecretKeyRow
                key={`${appDynamicSecret.id}-${keyName}`}
                index={nextIndex(appDynamicSecret.path)}
                depth={item.depth}
                keyName={keyName}
                envs={appDynamicSecret.envs}
                name={appDynamicSecret.name}
                otherKeysEnvIds={appDynamicSecret.otherKeysEnvIds}
                columns={columns}
              />
            ))}
          </AppSecretGroup>
        )
      }
      const groupRotatingSecrets = item.rotatingSecretIds
        .map((rid) => rotatingSecretsById.get(rid))
        .filter((rs): rs is RotatingSecretType => Boolean(rs))
      const rotatingByEnvId = new Map<string, RotatingSecretType>()
      for (const rs of groupRotatingSecrets)
        if (rs.environment?.id) rotatingByEnvId.set(rs.environment.id, rs)
      // A hidden env's rotation of these keys isn't one of the group's, yet is no gap to set up
      const sourceByEnvId = rotationSourceByEnv(
        new Map([...rotatingByEnvId].map(([envId, rs]) => [envId, rs.id])),
        item.appSecrets,
        checkedSet
      )
      const headRs = groupRotatingSecrets[0]
      return (
        <AppSecretGroup
          key={`group-${item.groupKey}`}
          kind="rotation"
          groupId={`rotation:${item.groupKey}`}
          icon={FaArrowsRotate}
          displayName={headRs?.name ?? 'Rotating secret'}
          providerId={headRs?.provider}
          path={headRs?.path ?? item.appSecrets[0]?.path ?? secretPath}
          columns={columns}
          environments={orderedEnvironments}
          sourceByEnvId={sourceByEnvId}
          depth={item.depth}
          canSetUp={userCanCreateRotation}
          onSetUp={handleGroupSetUp}
          renderPresent={(envId) => (
            <RotationStatusCell
              rotatingSecret={rotatingByEnvId.get(envId)!}
              onManage={handleManageRotation}
            />
          )}
        >
          {item.appSecrets.map((s) => renderRow(s, item.depth))}
        </AppSecretGroup>
      )
    })
  }

  const renderEmptyState = () => {
    if (hasContent || searchQuery) {
      const menuActive = filterIsActive(filter)
      const hasQualifiers = hasRegularOnlyFacet(parsedSearch) || parsedSearch.dynamic
      // A plain keyword search (no menu filter, no qualifiers) still offers "Create".
      const pureTextSearch = searchQuery.trim() !== '' && !menuActive && !hasQualifiers
      return (
        <EmptyState
          title={pureTextSearch ? `No results for "${searchQuery}"` : 'No matching secrets'}
          subtitle={
            pureTextSearch ? 'Try adjusting your search term' : 'Try adjusting your search or filters'
          }
          graphic={
            <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
              <MdSearchOff />
            </div>
          }
        >
          {pureTextSearch ? (
            userCanCreateSecrets &&
            normalizeKey(searchQuery) !== '' && (
              <div className="mt-4">
                <Button variant="primary" onClick={handleCreateSecretFromSearch}>
                  <FaPlus /> Create &quot;{normalizeKey(searchQuery)}&quot;
                </Button>
              </div>
            )
          ) : (
            <div className="mt-4">
              <Button
                variant="primary"
                onClick={() => {
                  setFilter(EMPTY_SECRET_FILTER)
                  setSearchQuery('')
                }}
              >
                <FaXmark /> Clear filters
              </Button>
            </div>
          )}
        </EmptyState>
      )
    }

    // Nothing can be added without an environment to add it to
    if (orderedEnvironments.length === 0) {
      const scheduled = deletedEnvs.environments.length
      return (
        <EmptyState
          title="No environments"
          subtitle={
            scheduled > 0
              ? `You have access to 0 Environments in this App. ${scheduled} more ${scheduled === 1 ? 'is' : 'are'} scheduled for deletion.`
              : 'You have access to 0 Environments in this App.'
          }
          graphic={
            <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
              <BsListColumnsReverse />
            </div>
          }
        >
          {userCanCreateEnvironments ? (
            <Button
              variant="primary"
              icon={FaPlus}
              onClick={() => newEnvironmentRef.current?.openModal()}
            >
              New Environment
            </Button>
          ) : (
            <></>
          )}
        </EmptyState>
      )
    }

    return (
      <EmptyState
        title="No secrets"
        subtitle={`There are no secrets in ${checkedLabel} here yet. Add a secret or a folder, or import a .env file.`}
        graphic={
          <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
            <MdPassword />
          </div>
        }
      >
        {userCanCreateSecrets && (
          // A phone has no room for the three in a row: there they stack, one width and height
          <div className="flex w-full max-w-[16rem] flex-col gap-2 sm:w-auto sm:max-w-none sm:flex-row sm:items-center sm:gap-4">
            <Button
              variant="outline"
              classString="max-sm:py-2"
              onClick={() => importDialogRef.current?.openModal()}
            >
              <TbDownload /> Import secrets
            </Button>
            <Button
              variant="outline"
              classString="max-sm:py-2"
              onClick={() => newFolderDialogRef.current?.openModal()}
            >
              <FaFolderPlus /> New Folder
            </Button>
            {/* The whole menu: rotating and dynamic secrets start here too when there is no toolbar */}
            {renderNewSecretMenu('New Secret', 'max-sm:py-2')}
          </div>
        )}
      </EmptyState>
    )
  }

  const revealAll = (
    <Button
      variant="outline"
      classString="shrink-0"
      onClick={toggleGlobalReveal}
      aria-label={allRevealed ? 'Mask all' : 'Reveal all'}
      title={allRevealed ? 'Mask all' : 'Reveal all'}
    >
      <div className="flex items-center gap-2">
        {allRevealed ? <FaEyeSlash /> : <FaEye />}
        <span className="hidden xl:inline">{allRevealed ? 'Mask all' : 'Reveal all'}</span>
      </div>
    </Button>
  )

  return (
    <SecretReferenceContext.Provider value={liveReferenceContext}>
      {/* Flex column so the grid wrapper (flex-1) is the only scrolling region —
          search/deploy/toolbar stay pinned above it */}
      <section className="space-y-4 flex flex-col flex-1 min-h-0" {...fileDrop.dropTarget}>
        {/* What's in view: the env picker and the folder path, kept to one short line */}
        <div className="flex w-full min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
          <div className="flex min-w-0 items-center gap-2">
            <EnvironmentsMenu
              id="secrets"
              title={viewTitle}
              environments={orderedEnvironments}
              checkedEnvIds={checkedSet}
              dirtyEnvIds={dirtyEnvSet}
              onToggle={handleToggleEnv}
              onSolo={handleSoloEnv}
              onShowAll={showAllEnvs}
              onNewEnvironment={
                userCanCreateEnvironments ? () => newEnvironmentRef.current?.openModal() : undefined
              }
              newEnvironmentPlan={newEnvPaywalled ? newEnvPlan : undefined}
            />
            {checkedEnvironments.length < orderedEnvironments.length && (
              <button
                type="button"
                onClick={showAllEnvs}
                className="whitespace-nowrap text-xs text-emerald-600 hover:underline dark:text-emerald-400"
                title="Show every environment"
              >
                Show all
              </button>
            )}
          </div>
          <PathBreadcrumbs
            basePath={basePath}
            path={pathSegments}
            buildHref={withEnvSelection}
            folders={pathOptions}
            onNavigate={goToPath}
          />
          {/* The changes and Deploy, at the line's right. No box on a phone, where they float or are gone */}
          <div className="flex min-w-0 items-center max-md:contents sm:pr-4 md:ml-auto">
            <DeployControls {...deployControls} />
          </div>
        </div>

        {/* Wraps only when search, filter and sort can't keep 20rem beside + Secret and Mask all */}
        {/* From xl, where a selection's actions join this row, the search gives way rather than the row wrap */}
        <div className="flex w-full flex-col items-stretch justify-between gap-2 border-b border-neutral-500/20 pb-4 md:flex-row md:flex-wrap md:items-center xl:flex-nowrap">
          <div className="flex min-w-0 items-center gap-2 md:grow md:basis-80">
            {/* Selecting rows on a narrower screen, their actions take the place of search, filter and sort */}
            {selecting && (
              <div className="hidden min-w-0 flex-1 [container-type:inline-size] md:max-xl:flex">
                {selectionBar}
              </div>
            )}
            <div
              className={clsx(
                'relative flex min-w-0 flex-1 items-center rounded-md bg-zinc-100 px-2 dark:bg-zinc-800 md:flex-initial',
                selecting && 'md:max-xl:hidden'
              )}
            >
              <div className="">
                <FaSearch className="text-neutral-500" />
              </div>
              <input
                placeholder="Search keys or values"
                className="custom min-w-0 w-full bg-zinc-100 dark:bg-zinc-800 placeholder:text-neutral-500 py-1 text-xs md:w-40"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              <FaTimesCircle
                className={clsx(
                  'cursor-pointer text-neutral-500 transition-opacity ease',
                  searchQuery ? 'opacity-100' : 'opacity-0'
                )}
                role="button"
                onClick={() => setSearchQuery('')}
              />
            </div>
            <div className={clsx('relative shrink-0', selecting && 'md:max-xl:hidden')}>
              <FilterMenu filter={filter} setFilter={setFilter} availableTags={availableTags} />
            </div>
            <div className={clsx('relative shrink-0', selecting && 'md:max-xl:hidden')}>
              <SortMenu sort={sort} setSort={setSort} />
            </div>
            {/* A phone keeps it here; elsewhere it is at the toolbar's right */}
            {hasContent && !selecting && <div className="shrink-0 md:hidden">{revealAll}</div>}
          </div>

          {/* A phone has + Secret below, beside the selection */}
          {showsGridActions && (
            <div
              className="flex min-w-0 items-center gap-2 max-md:hidden sm:pr-4 md:ml-auto"
              inert={loadingGrid || savingAndFetching}
            >
              {/* Selecting rows, Reveal all goes into their actions, which slide in in its place */}
              {hasContent && (
                <SmoothWidth>
                  {selecting ? <div className="hidden xl:flex">{selectionBar}</div> : revealAll}
                </SmoothWidth>
              )}
              {renderNewSecretMenu(
                <span>
                  <span className="hidden xl:inline">New </span>Secret
                </span>
              )}
            </div>
          )}
        </div>

        {/* Not only while there are changes: discarding the last one in it must leave its Undo */}
        <DeployPreviewDialog
          ref={previewRef}
          changes={secretChanges}
          syncsByEnvId={syncsByEnvId}
          onDiscard={confirmDiscard}
          onDeploy={handleSaveChanges}
          onDiscardChanges={handleDiscardSomeChanges}
        />
        {unsavedChanges && (
          <>
            <DiscardChangesDialog
              ref={discardRef}
              changes={secretChanges}
              onDiscard={handleDiscardChanges}
            />
            <LeaveWithChangesDialog
              ref={leaveDialogRef}
              changes={secretChanges}
              syncsByEnvId={syncsByEnvId}
              onDiscard={handleDiscardChanges}
              onDeploy={async () => {
                try {
                  // Not once the page has been left another way, while the deploy was read back
                  return (await handleSaveChanges()) !== false && !leftRef.current?.signal.aborted
                } catch {
                  return false
                }
              }}
            />
          </>
        )}

        {checkedEnvironments.length > 0 && (
          <MultiEnvImportDialog
            environments={checkedEnvironments}
            path={secretPath}
            addSecrets={bulkAddNewClientSecrets}
            ref={importDialogRef}
          />
        )}

        <GenericDialog
          ref={newFolderDialogRef}
          title="Create a Folder"
          onClose={() => setNewFolderName('')}
        >
          <div className="space-y-2 py-4">
            <p className="text-neutral-500">
              A new folder will be created at{' '}
              <code className="border border-neutral-500/20 rounded-full px-1 py-0.5 font-semibold">
                {`${secretPath === '/' ? '' : secretPath}/`}
                <span className="text-emerald-500">{newFolderName}</span>
              </code>{' '}
              in {checkedLabel}.
            </p>
            <form className="flex items-end justify-between gap-4" onSubmit={handleCreateFolder}>
              <Input
                value={newFolderName}
                setValue={handleUpdateNewFolderName}
                label="Folder name"
                required
                maxLength={32}
                autoFocus
              />
              <Button
                type="submit"
                variant="primary"
                disabled={newFolderName.length === 0}
                isLoading={createFolderPending}
              >
                Create
              </Button>
            </form>
          </div>
        </GenericDialog>

        <BrokenReferencesDialog
          ref={refWarningDialogRef}
          warnings={refWarnings}
          onSaveAnyway={handleSaveWithBrokenRefs}
          onClose={() => {
            refDecisionRef.current?.(false)
            refDecisionRef.current = null
          }}
        />

        {showsGridActions && (
          // A phone's row for the selection and + Secret, which are up in the toolbar elsewhere. A
          // size container: the selection bar drops its labels by this row's width, not the window's
          <div
            // While loading, the real controls hold their places, switched off; a deploy replaces what they'd edit
            inert={loadingGrid || savingAndFetching}
            className={clsx(
              'flex flex-row items-center justify-between gap-2 [container-type:inline-size] md:hidden',
              loadingGrid && 'opacity-60'
            )}
          >
            <div className="ml-auto flex min-w-0 items-center justify-end gap-2 sm:gap-4 sm:pr-4">
              {selectionBar}
              {renderNewSecretMenu(
                <span className="hidden sm:inline">
                  <span className="hidden xl:inline">New </span>Secret
                </span>
              )}
            </div>
          </div>
        )}

        {loadingGrid ? (
          savedShape === undefined ? (
            // Holds the grid's place until the remembered layout is read, rather than guess at it
            <div className="min-h-0 flex-1" />
          ) : (
            <AppSecretsSkeleton
              shape={skeletonShape}
              selectedEnvIds={selectedEnvIds}
              viewport={viewport}
              columnWidths={columnWidths}
              keyColumn={keyColumn}
              reorderable={canReorderEnvs && skeletonShape.envs.length > 1}
            />
          )
        ) : !userCanReadEnvironments || !userCanReadSecrets ? (
          <>
            <EmptyState
              title="Access restricted"
              subtitle="You don't have the permissions required to view Secrets in this app."
              graphic={
                <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
                  <FaBan />
                </div>
              }
            >
              {/* Creating an environment reads no secret; its button is otherwise in the grid's header */}
              {userCanCreateEnvironments ? (
                <CreateEnvironmentDialog ref={newEnvironmentRef} appId={app} />
              ) : (
                <></>
              )}
            </EmptyState>
            {scheduledEnvironments}
          </>
        ) : loadFailed && !hasContent ? (
          <>
            <EmptyState
              title="Couldn't load secrets"
              subtitle="Something went wrong while fetching or decrypting this App's secrets."
              graphic={
                <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
                  <FaTimesCircle />
                </div>
              }
            >
              <Button
                variant="outline"
                icon={FaArrowsRotate}
                onClick={() => window.location.reload()}
              >
                Reload
              </Button>
            </EmptyState>
            {scheduledEnvironments}
          </>
        ) : (
          // The scroller is the only scrolling region, on both axes: headers stick to
          // its top and the key column to its left edge. `isolate` keeps the sticky
          // cells' z-indices below dialogs; its size centers the empty states and stretches them.
          // The wrapper hosts the sideways-scroll cues, which mustn't scroll with it.
          // Switched off while a deploy is out: its snapshot replaces the rows, edits made meanwhile included.
          <div className="relative flex min-h-0 flex-1 flex-col" inert={savingAndFetching}>
          <div
            ref={gridScrollerRef}
            className={clsx(
              'isolate min-h-0 flex-1 overflow-auto [container-type:size]',
              // Room to scroll the last row clear of a phone's floating deploy controls
              'max-md:pb-14',
              // A phone with several envs pages through them: a swipe comes to rest with one env
              // beside the key column, or a slim column at the right edge, and a fast one passes
              // no env by. Firefox skips a snap area that's out of view up or down, and the header
              // row sits in the top scroll padding: each header's area reaches down the grid
              layout.envColumnWidth &&
                'snap-x snap-mandatory [&_th[data-checked]]:snap-start [&_th[data-checked]]:snap-always [&_th[data-env-column]:not([data-checked])]:snap-end [&_th[data-env-column]]:scroll-mb-[100cqh]'
            )}
            data-paged={layout.envColumnWidth ? '' : undefined}
            // Focus and scrollIntoView keep fields clear of the sticky header, the key
            // column and the scroll-right pill. A phone has no pill at its right edge, and a
            // value spans the rest of the screen: right padding would scroll it on every tap
            style={{
              scrollPaddingTop: '2.5rem',
              scrollPaddingLeft: layout.keyColumnInset,
              scrollPaddingRight: viewport.width < PHONE_MAX ? 0 : '3rem',
            }}
          >
            <table
              className={clsx(
                GRID_TABLE,
                // The new-environment column lights up as one button
                userCanCreateEnvironments &&
                  '[&_[data-new-env-cell]]:cursor-pointer [&:has([data-new-env-cell]:hover)_[data-new-env-cell]]:bg-zinc-200 dark:[&:has([data-new-env-cell]:hover)_[data-new-env-cell]]:bg-zinc-700/60'
              )}
              style={
                {
                  minWidth: layout.tableMinWidth,
                  width: layout.tableWidth,
                  '--row-gutter': `${gutterRem}rem`,
                } as CSSProperties
              }
              data-mark-empty-keys={emptyKeysMarked ? '' : undefined}
              onClick={userCanCreateEnvironments ? handleGridClick : undefined}
              onMouseOver={handleGridMouseOver}
              onMouseLeave={() => markHoveredHeader(null)}
            >
              <colgroup>
                <col data-col-id={keyColumn} style={{ width: layout.keyColumnWidth }} />
                {columns.map((column) => {
                  const columnId = envColumnId(column.env.id, column.checked && envAlone)
                  const custom = column.checked ? columnWidths[columnId] : undefined
                  return (
                    <col
                      key={column.env.id}
                      data-col-id={columnId}
                      data-checked={column.checked ? '' : undefined}
                      style={
                        !column.checked
                          ? { width: SLIM_COLUMN_WIDTH }
                          : layout.envColumnWidth
                            ? { width: layout.envColumnWidth }
                            : custom !== undefined
                              ? { width: `${clampColumnPx(custom)}px` }
                              : undefined
                      }
                    />
                  )
                })}
                <col className="max-md:hidden" style={{ width: `${trailingRem}rem` }} />
              </colgroup>
              <SecretsGridHeader
                columns={columns}
                appId={app}
                canCreateEnvironments={userCanCreateEnvironments}
                allowReordering={allowEnvReordering}
                dirtyEnvIds={dirtyEnvSet}
                envCount={orderedEnvironments.length}
                restoreCount={isolatedRestoreCount}
                environments={orderedEnvironments}
                onToggle={handleToggleEnv}
                onSolo={handleSoloEnv}
                onShowAll={showAllEnvs}
                onMove={handleMoveEnv}
                onDrop={handleDropEnv}
                onExport={handleExportEnv}
                revealedEnvIds={revealedEnvIds}
                onToggleReveal={toggleEnvReveal}
                keyColumnId={keyColumn}
                onResizePreview={handleResizePreview}
                onResize={setColumnWidth}
                newEnvironmentRef={newEnvironmentRef}
                envContents={envContents}
                selection={headerSelection}
                syncsByEnvId={syncsByEnvId}
                syncsHref={`${basePath}/syncing`}
                onOpenDeleted={setOpenDeletedId}
              />
              <GridBody envs={selectedEnvIds?.join(',') ?? ''} jumpTo={secretToHighlight}>
                {hasResults ? (
                  <>
                    {renderSecretRows()}
                  </>
                ) : (
                  <tr>
                    <td colSpan={colSpan} className="p-0">
                      {/* Centered in view however the grid scrolls, and as tall as the space under the header */}
                      <div
                        className={clsx(
                          'sticky left-0 flex min-h-[calc(100cqh-2.25rem-1px)] w-[100cqw] flex-col justify-center py-10',
                          // The drop hint lands on the same spot
                          fileDrop.over && 'opacity-0'
                        )}
                      >
                        {renderEmptyState()}
                      </div>
                    </td>
                  </tr>
                )}
              </GridBody>
            </table>
          </div>
          <GridScrollControls scrollerRef={gridScrollerRef} />
          {fileDrop.over && <EnvFileDropHint>Drop your .env file to import it</EnvFileDropHint>}
          <MoveToFolderDialog
            ref={moveDialogRef}
            folders={folderPaths}
            from={selectedPaths}
            count={selection.length}
            onMove={handleMoveSelected}
          />
          {/* The env is read fresh: enabling SSE from inside a set-up dialog has to show in it */}
          {setUpDialog?.kind === 'rotation' && (
            <CreateRotatingSecretDialog
              key={setUpDialog.nonce}
              ref={setUpDialogRef}
              environment={dialogEnvFor(setUpDialog.env.id) ?? setUpDialog.env}
              path={setUpDialog.path}
              initialState={setUpDialog.prefill}
              onCreated={() => {
                refetch()
                refetchRotating()
              }}
            />
          )}
          {setUpDialog?.kind === 'dynamic' && (
            <CreateDynamicSecretDialog
              key={setUpDialog.nonce}
              ref={setUpDialogRef}
              environment={dialogEnvFor(setUpDialog.env.id) ?? setUpDialog.env}
              path={setUpDialog.path}
              initialState={setUpDialog.prefill}
              onCreated={() => refetch()}
            />
          )}
          <GenericDialog
            ref={envPickerRef}
            title={newGroupKind === 'rotation' ? 'New rotating secret' : 'New dynamic secret'}
            size="sm"
          >
            <div className="space-y-3 pt-2">
              <p className="text-2xs text-neutral-500">
                Pick the environment to create it in. You can set it up in the others from its row
                afterwards.
              </p>
              <div className="grid gap-1">
                {orderedEnvironments.map((env) => (
                  <button
                    key={env.id}
                    type="button"
                    onClick={() => {
                      envPickerRef.current?.closeModal()
                      openNewGroupDialog(newGroupKind, env.id)
                    }}
                    className="flex items-center gap-2 rounded-md px-3 py-2 text-left text-sm text-zinc-900 ring-1 ring-inset ring-neutral-500/20 transition-colors hover:bg-zinc-200 dark:text-zinc-100 dark:hover:bg-zinc-700"
                  >
                    <FaCircle className="shrink-0 text-[8px]" style={{ color: envColor(env) }} />
                    <span className="truncate">{env.name}</span>
                  </button>
                ))}
              </div>
            </div>
          </GenericDialog>
          <UpsellDialog ref={upsellDialogRef} targetPlan={upsellPlan} />
          {managedRotatingSecret && (
            <ManageRotatingSecretDialog
              key={managedRotation!.nonce}
              ref={manageRotationRef}
              rotatingSecret={managedRotatingSecret}
            />
          )}
          <DeleteAppFolderDialog
            target={folderDeleteTarget}
            onClose={() => setFolderDeleteTarget(null)}
            onDelete={handleDeleteFolders}
          />
          <EditAppFolderDialog
            target={folderEditTarget}
            folders={folderEnvIds}
            onClose={() => setFolderEditTarget(null)}
            onSave={handleEditFolders}
          />
          </div>
        )}
        <DeletedEnvironmentDialog
          environment={openDeleted}
          allowRestore={userCanDeleteEnvironments}
          restoringId={deletedEnvs.restoringId}
          onRestore={deletedEnvs.restore}
          onDeleteNow={async (environment) => {
            await deletedEnvs.deleteNow(environment)
            setOpenDeletedId(null)
          }}
          onClose={() => setOpenDeletedId(null)}
        />
      </section>
    </SecretReferenceContext.Provider>
  )
}
