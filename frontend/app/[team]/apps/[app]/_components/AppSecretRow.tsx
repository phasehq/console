import { ApiSecretTypeChoices, EnvironmentType, SecretTagType } from '@/apollo/graphql'
import clsx from 'clsx'
import {
  FaCheckSquare,
  FaCopy,
  FaEllipsisH,
  FaExclamationTriangle,
  FaRegSquare,
  FaTrashAlt,
  FaUndo,
} from 'react-icons/fa'
import { toast } from 'react-toastify'
import { FaCircle, FaHashtag } from 'react-icons/fa6'
import { AppSecret } from '../types'
import { organisationContext } from '@/contexts/organisationContext'
import { useCallback, useContext, useEffect, useMemo, useRef, useState, memo } from 'react'
import { Button } from '@/components/common/Button'
import { TagsDialog } from '@/components/environments/secrets/TagsDialog'
import { CommentDialog } from '@/components/environments/secrets/CommentDialog'
import { LabelFrom } from '@/components/environments/secrets/menuLabels'
import { areTagsAreSame } from '@/utils/tags'
import { EnvEntry, EnvValueCell, SecretWithFlags, focusNextGridField } from './EnvValueCell'
import {
  GRID_CELL_BASE,
  GRID_KEY_CELL,
  GRID_KEY_ROW_HOVER,
  GRID_ROW_BG,
  GRID_TRAILING_CELL,
  GRID_TRAY,
  NEW_ENV_CELL,
  GROUP_ACCENT,
  GridColumn,
  ROW_GUTTER_WIDTH,
} from './gridColumns'
import { tintFade } from './cellStatus'
import { DeletedEnvCell } from './DeletedEnvCell'
import {
  CellMenu,
  CellMenuDivider,
  CellMenuItem,
  CellActionsMode,
  useCellMenu,
  useContextMenuOpener,
  useSelectedCell,
  useWidthVar,
} from './CellActions'
import { LoadingEnvCell } from './LoadingEnvCell'

// Transparent and square: the key's part of the cell is the field (it lights up on hover/focus)
const KEY_INPUT_STYLE =
  'w-full font-mono custom bg-transparent transition ease ph-no-capture text-2xs 2xl:text-xs'
// On the group/key element itself, so plain hover/focus-within (group-* only reaches descendants)
const KEY_FIELD_FILL =
  'hover:bg-zinc-200 focus-within:bg-zinc-200 dark:hover:bg-zinc-700 dark:focus-within:bg-zinc-700'

type AppSecretWithFlags = Omit<AppSecret, 'envs'> & { envs: EnvEntry[] }

interface AppSecretRowProps {
  index: number
  /** Folder depth below the grid's root, for the tree indent */
  depth: number
  clientAppSecret: AppSecretWithFlags
  serverAppSecret?: AppSecret
  /** The shown env columns (and any scheduled for deletion), in header order */
  columns: GridColumn[]
  /** Another row has the same key in one of this row's envs */
  isDuplicate: boolean
  selected: boolean
  /** Some row is selected: the number gutters turn into checkboxes */
  selecting: boolean
  /** Shift extends the selection from the row toggled last */
  toggleSelected: (id: string, range: boolean) => void
  revealOnHover: boolean
  /** Envs whose values are shown, from their header menus or "Reveal all" */
  revealedEnvIds: ReadonlySet<string>
  /** Env whose value cell should flash (deep links) */
  highlightedEnvId: string | null
  /** Where the key's and values' actions show (?actions=) */
  actionsMode: CellActionsMode
  /** Base app-level permissions, computed once by the grid */
  canUpdateSecrets: boolean
  canDeleteSecrets: boolean
  canCreateLockbox: boolean
  updateKey: (id: string, key: string) => void
  /** One env's value type: values of one key can differ in type */
  updateValueType: (id: string, envId: string, type: ApiSecretTypeChoices) => void
  updateTags: (id: string, tags: SecretTagType[]) => void
  updateComment: (id: string, comment: string) => void
  updateValue: (id: string, envId: string, value: string) => void
  addEnvValue: (id: string, env: EnvironmentType) => void
  deleteEnvValue: (id: string, env: EnvironmentType) => void
  deleteKey: (id: string) => void
  /** Logs reveals of saved values */
  logReads: (ids: string[]) => void
}

const AppSecretRowComponent = ({
  index,
  depth,
  clientAppSecret,
  serverAppSecret,
  columns,
  isDuplicate,
  selected,
  selecting,
  toggleSelected,
  revealOnHover,
  revealedEnvIds,
  highlightedEnvId,
  actionsMode,
  canUpdateSecrets,
  canDeleteSecrets,
  canCreateLockbox,
  updateKey,
  updateValueType,
  updateTags,
  updateComment,
  updateValue,
  addEnvValue,
  deleteEnvValue,
  deleteKey,
  logReads,
}: AppSecretRowProps) => {
  const { activeOrganisation: organisation } = useContext(organisationContext)
  // The key menu (tags and comment dialogs) mounts on first hover/focus, like the value menus
  const [keyTrayMounted, setKeyTrayMounted] = useState(false)

  const clientByEnv = useMemo(
    () => new Map(clientAppSecret.envs.map((entry) => [entry.env.id!, entry])),
    [clientAppSecret.envs]
  )
  const serverByEnv = useMemo(
    () => new Map((serverAppSecret?.envs ?? []).map((entry) => [entry.env.id!, entry])),
    [serverAppSecret]
  )

  const checkedColumns = columns.filter((column) => column.checked)
  const checkedEntries = checkedColumns
    .map((column) => clientByEnv.get(column.env.id))
    .filter((entry): entry is EnvEntry => Boolean(entry?.secret))

  const secretIsNew = !serverAppSecret
  const isRotating = checkedEntries.some((entry) => Boolean(entry.secret!.rotatingSecretId))

  // Tags and comment are edited for every checked env at once, shown from the first one. Each
  // value has its own type, set from its menu
  const leadSecret = checkedEntries[0]?.secret
  const secretTags = leadSecret?.tags ?? []
  const secretComment = leadSecret?.comment ?? ''

  const stagedForDelete =
    checkedEntries.length > 0 &&
    checkedEntries.every((entry) => (entry.secret as SecretWithFlags).stagedForDelete)

  const modified =
    !secretIsNew &&
    (serverAppSecret!.key !== clientAppSecret.key ||
      checkedColumns.some((column) => {
        const client = clientByEnv.get(column.env.id)?.secret as SecretWithFlags | null
        const server = serverByEnv.get(column.env.id)?.secret
        if (!client || !server) return Boolean(client) !== Boolean(server)
        return (
          client.value !== server.value ||
          (client.path || '/') !== (server.path || '/') ||
          client.type !== server.type ||
          (client.comment ?? '') !== (server.comment ?? '') ||
          !areTagsAreSame(client.tags ?? [], server.tags ?? []) ||
          Boolean(client.stagedForDelete)
        )
      }))

  // A rename touches the envs shown when it is made; a value elsewhere keeps the old name. Read
  // from the row's own envs: a hidden env has no column
  const renameSkipsEnvs =
    !secretIsNew && serverAppSecret!.key !== clientAppSecret.key
      ? clientAppSecret.envs
          .filter((entry) => entry.secret && entry.secret.key !== clientAppSecret.key)
          .map((entry) => entry.env.name!)
      : []
  const inHiddenEnvs = clientAppSecret.envs.some(
    (entry) =>
      entry.secret && !columns.some((column) => column.checked && column.env.id === entry.env.id)
  )

  const userCanUpdateSecrets = canUpdateSecrets || secretIsNew
  // Rotating values belong to the engine; delete them through its manage dialog
  const userCanDeleteSecrets = !isRotating && (canDeleteSecrets || secretIsNew)

  const prodEntry = clientAppSecret.envs.find(
    (entry) => entry.env.envType?.toLowerCase() === 'prod'
  )
  // Plain secrets only: configs repeat across envs by design, and sealed values can't be read to compare
  const isPlainSecret = (secret?: EnvEntry['secret']) =>
    Boolean(secret) && (secret!.type ?? ApiSecretTypeChoices.Secret) === ApiSecretTypeChoices.Secret
  const repeatsProd = (entry: EnvEntry) =>
    entry !== prodEntry &&
    isPlainSecret(entry.secret) &&
    isPlainSecret(prodEntry?.secret) &&
    entry.secret!.value === prodEntry!.secret!.value

  const keyInputRef = useRef<HTMLInputElement>(null)
  const keyMenu = useCellMenu()
  const keyMoreRef = useRef<HTMLButtonElement>(null)
  const keyContextMenu = useContextMenuOpener(keyMenu, keyInputRef)
  const keyFieldRef = useRef<HTMLDivElement>(null)
  const { selected: keySelected, select: selectKey } = useSelectedCell(
    keyFieldRef,
    actionsMode === 'focus'
  )
  // Inside the key field, its marks and buttons sit over the key's end: the key stops short of
  // them, by their measured widths
  const keyMarksRef = useRef<HTMLDivElement>(null)
  const keyRailRef = useRef<HTMLDivElement>(null)
  useWidthVar('--marks', keyMarksRef, keyFieldRef, actionsMode === 'inline')
  useWidthVar('--rail', keyRailRef, keyFieldRef, actionsMode === 'inline' && keyTrayMounted)

  // Focus new keys right away (imports arrive in bulk, so they don't steal focus)
  useEffect(() => {
    if (secretIsNew && !clientAppSecret.isImported) keyInputRef.current?.focus()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleUpdateKey = (e: React.ChangeEvent<HTMLInputElement>) => {
    const { selectionStart } = e.target
    updateKey(clientAppSecret.id, e.target.value.replace(/ /g, '_').toUpperCase())
    requestAnimationFrame(() => {
      if (keyInputRef.current) {
        keyInputRef.current.selectionStart = selectionStart
        keyInputRef.current.selectionEnd = selectionStart
      }
    })
  }

  // Adapter for the shared Tags/Comment dialogs, which report handlePropertyChange(id, property, value)
  const handleKeyLevelPropertyChange = useCallback(
    (secretId: string, property: string, value: any) => {
      if (property === 'tags') updateTags(secretId, value)
      else if (property === 'comment') updateComment(secretId, value)
    },
    [updateTags, updateComment]
  )

  // Tags, comment and delete, as each layout shows them
  const keyActions = (labelFrom: LabelFrom, withDelete = true) => (
    <>
      {organisation && (
        <TagsDialog
          orgId={organisation.id}
          secretName={clientAppSecret.key}
          secretId={clientAppSecret.id}
          tags={secretTags}
          handlePropertyChange={handleKeyLevelPropertyChange}
          disabled={stagedForDelete || !userCanUpdateSecrets}
          compact
          labelFrom={labelFrom}
          size="sm"
        />
      )}
      {/* Offered to read-only roles too: the dialog is where a comment is read */}
      {!stagedForDelete && (
        <CommentDialog
          secretName={clientAppSecret.key}
          secretId={clientAppSecret.id}
          comment={secretComment}
          handlePropertyChange={handleKeyLevelPropertyChange}
          userCanUpdateSecrets={userCanUpdateSecrets}
          compact
          labelFrom={labelFrom}
          size="sm"
        />
      )}
      {withDelete && userCanDeleteSecrets && (
        <Button
          title={
            stagedForDelete
              ? 'Restore this secret'
              : inHiddenEnvs
                ? 'Delete this secret from the shown environments'
                : 'Delete this secret'
          }
          variant="danger"
          size="sm"
          tabIndex={-1}
          onClick={() => deleteKey(clientAppSecret.id)}
        >
          <span className="flex h-5 items-center">
            {stagedForDelete ? <FaUndo /> : <FaTrashAlt />}
          </span>
        </Button>
      )}
    </>
  )

  const rowTint = stagedForDelete
    ? 'bg-red-400/20 dark:bg-red-400/10'
    : secretIsNew
      ? 'bg-emerald-400/20 dark:bg-emerald-400/10'
      : modified
        ? 'bg-amber-400/20 dark:bg-amber-400/10'
        : ''

  const keyTextColor = stagedForDelete
    ? 'text-red-700 dark:text-red-400 line-through'
    : secretIsNew
      ? 'text-emerald-700 dark:text-emerald-200'
      : modified
        ? 'text-amber-700 dark:text-amber-300'
        : 'text-zinc-900 dark:text-zinc-100'

  return (
    <tr className="group bg-zinc-100 dark:bg-zinc-800">
      <td
        className={clsx(
          GRID_CELL_BASE,
          GRID_KEY_CELL,
          GRID_ROW_BG,
          GRID_KEY_ROW_HOVER,
          'align-top',
          // Rotating rows carry the group header's emerald accent
          isRotating && GROUP_ACCENT
        )}
      >
        <div
          className={clsx(
            'flex h-full items-start gap-2 pl-2 transition-colors',
            tintFade(rowTint !== ''),
            rowTint
          )}
        >
          {/* Number and checkbox share one centre: swapping them on hover moves nothing */}
          <div
            className={clsx(
              'relative flex h-9 shrink-0 items-center justify-center font-mono text-2xs text-neutral-500',
              ROW_GUTTER_WIDTH
            )}
            style={depth ? { marginLeft: `${depth}rem` } : undefined}
          >
            {isRotating ? (
              index + 1
            ) : (
              <button
                type="button"
                role="checkbox"
                aria-checked={selected}
                aria-label={`Select ${clientAppSecret.key || 'this secret'}`}
                onClick={(e) => toggleSelected(clientAppSecret.id, e.shiftKey)}
                // Reaches into the padding either side: the gutter alone is a thin target.
                // Its label names the key, which stays out of analytics
                className="absolute inset-y-0 -inset-x-2 flex items-center justify-center ph-no-capture"
              >
                <span className={selecting ? 'hidden' : 'group-hover:hidden'}>{index + 1}</span>
                <span className={clsx('text-xs', selecting ? 'block' : 'hidden group-hover:block')}>
                  {selected ? <FaCheckSquare className="text-emerald-500" /> : <FaRegSquare />}
                </span>
              </button>
            )}
          </div>
          {/* group/key: the row is an unnamed `group`, so the key menu is scoped to this area */}
          <div
            className={clsx(
              'group/key relative min-w-0 flex-1 self-stretch py-0.5 ring-inset transition-colors focus:outline-none',
              KEY_FIELD_FILL,
              clientAppSecret.key === ''
                ? 'ring-1 ring-red-500'
                : isDuplicate
                  ? 'ring-1 ring-amber-500'
                  : 'ring-zinc-500 focus-within:ring-1',
              // Still lit while one of its dialogs has the focus
              keySelected && 'bg-zinc-200 ring-1 dark:bg-zinc-700'
            )}
            ref={keyFieldRef}
            onMouseEnter={() => setKeyTrayMounted(true)}
            onFocus={() => {
              setKeyTrayMounted(true)
              selectKey()
            }}
            // A click on a key that can't be edited still selects it
            tabIndex={actionsMode === 'focus' ? -1 : undefined}
            {...(actionsMode === 'inline' ? keyContextMenu : {})}
          >
            <input
              ref={keyInputRef}
              disabled={stagedForDelete || !userCanUpdateSecrets}
              className={clsx(
                KEY_INPUT_STYLE,
                tintFade(stagedForDelete || secretIsNew || modified),
                keyTextColor,
                // Medium weight + slight tracking keep JetBrains Mono legible at 12px
                'font-medium tracking-wide',
                actionsMode === 'inline' &&
                  'pr-[calc(var(--marks,0px)+0.5rem)] group-focus-within/key:pr-[calc(var(--rail,0px)+0.25rem)]'
              )}
              value={clientAppSecret.key}
              onChange={handleUpdateKey}
              onBlur={() => {
                // Back to the key's start once editing ends
                if (actionsMode === 'inline' && keyInputRef.current)
                  keyInputRef.current.scrollLeft = 0
              }}
              onKeyDown={(e) => {
                // Skip the hover menu's controls, like the single-env key field
                if (e.key === 'Tab' && !e.shiftKey && focusNextGridField(e.currentTarget))
                  e.preventDefault()
              }}
              title={isDuplicate ? 'Another secret uses this key in the same environment' : undefined}
            />

            <div
              ref={keyMarksRef}
              className={clsx(
                'pointer-events-none absolute right-1 flex items-center gap-1 text-2xs opacity-100 group-focus-within/key:opacity-0 group-hover/key:opacity-0',
                // On the key's line, however tall the row
                actionsMode === 'inline' ? 'top-0 h-9' : 'top-1/2 -translate-y-1/2'
              )}
            >
              <div className="flex items-center gap-0.5">
                {secretTags.map((tag) => (
                  <FaCircle key={`tag-indicator-${tag.id}`} className="text-[8px]" color={tag.color} />
                ))}
              </div>
              {secretComment.length > 0 && <FaHashtag className="text-emerald-500" />}
            </div>

            {/* Rises above the row on hover so it never covers the key. The key column
                hugs its content, so the menu may overhang into the first env column */}
            {actionsMode === 'tray' && keyTrayMounted && (
              <div
                className={clsx(
                  'absolute bottom-full left-0 flex w-max min-w-full items-center gap-1 font-sans',
                  GRID_TRAY,
                  // Hidden, it sits over the key — it must not take clicks meant for the field
                  'pointer-events-none translate-y-full opacity-0 transition ease group-focus-within/key:pointer-events-auto group-focus-within/key:translate-y-0 group-focus-within/key:opacity-100 group-hover/key:pointer-events-auto group-hover/key:translate-y-0 group-hover/key:opacity-100'
                )}
              >
                {keyActions('2xl')}
              </div>
            )}

            {/* Inside the key field, where its tag and comment marks sit; the rest in its menu. As
                wide as the field, it measures it: a narrow key column keeps only ⋯ */}
            {actionsMode === 'inline' && keyTrayMounted && (
              <div className="pointer-events-none absolute inset-x-1 top-0 flex h-9 items-center justify-end font-sans [container-type:inline-size]">
                <div
                  ref={keyRailRef}
                  className={clsx(
                    'flex items-center gap-px pl-3 [&_button]:px-1.5',
                    'bg-gradient-to-r from-transparent to-zinc-200 to-[0.75rem] dark:to-zinc-700',
                    // Only the buttons take clicks: the faded edge passes them to the key
                    keyMenu.place
                      ? 'opacity-100 [&_button]:pointer-events-auto'
                      : 'opacity-0 transition-opacity group-focus-within/key:opacity-100 group-hover/key:opacity-100 group-focus-within/key:[&_button]:pointer-events-auto group-hover/key:[&_button]:pointer-events-auto'
                  )}
                >
                  <span className="hidden items-center gap-px [@container_(min-width:12rem)]:flex">
                    {keyActions('never', false)}
                  </span>
                  {/* Too narrow for tags and comment: their marks stay, beside ⋯ */}
                  {(secretTags.length > 0 || secretComment.length > 0) && (
                    <span
                      aria-hidden
                      className="flex items-center gap-1 px-1 text-2xs [@container_(min-width:12rem)]:hidden"
                    >
                      <span className="flex items-center gap-0.5">
                        {secretTags.slice(0, 4).map((tag) => (
                          <FaCircle key={tag.id} className="text-[7px]" color={tag.color} />
                        ))}
                      </span>
                      {secretComment.length > 0 && <FaHashtag className="text-emerald-500" />}
                    </span>
                  )}
                  <Button
                    ref={keyMoreRef}
                    variant="menu"
                    size="sm"
                    tabIndex={-1}
                    title="More actions · or right-click the key"
                    aria-haspopup="menu"
                    aria-expanded={Boolean(keyMenu.place)}
                    onClick={() =>
                      keyMenu.place ? keyMenu.close() : keyMenu.openFrom(keyMoreRef.current!)
                    }
                  >
                    <span className="flex h-5 items-center">
                      <FaEllipsisH />
                    </span>
                  </Button>
                </div>
              </div>
            )}
            {actionsMode === 'inline' && (
              <CellMenu menu={keyMenu} label={clientAppSecret.key || 'Key'} anchorRef={keyMoreRef}>
                <CellMenuItem
                  icon={FaCopy}
                  label="Copy key"
                  onClick={() =>
                    navigator.clipboard
                      .writeText(clientAppSecret.key)
                      .then(() => toast.info('Copied', { autoClose: 1500 }))
                  }
                />
                {/* Also here for a key column too narrow to show them */}
                {keyActions('always', false)}
                {!isRotating && (
                  <CellMenuItem
                    icon={selected ? FaCheckSquare : FaRegSquare}
                    label={selected ? 'Deselect' : 'Select'}
                    onClick={() => toggleSelected(clientAppSecret.id, false)}
                  />
                )}
                {userCanDeleteSecrets && (
                  <>
                    <CellMenuDivider />
                    <CellMenuItem
                      icon={stagedForDelete ? FaUndo : FaTrashAlt}
                      label={stagedForDelete ? 'Restore secret' : 'Delete secret'}
                      onClick={() => deleteKey(clientAppSecret.id)}
                      danger
                    />
                  </>
                )}
              </CellMenu>
            )}

            {/* Under the key once it's clicked, in the cell's flow. Pressing a button keeps the
                focus in the field (see the value cell's bar) */}
            {actionsMode === 'focus' && keyTrayMounted && (
              <div
                className={clsx(
                  'flex-wrap items-center gap-1 pb-0.5 pt-1 font-sans',
                  keySelected ? 'flex' : 'hidden'
                )}
                onMouseDown={(e) => {
                  if (e.currentTarget.contains(e.target as Node)) e.preventDefault()
                }}
              >
                {keyActions('always')}
              </div>
            )}

            {renameSkipsEnvs.length > 0 && (
              <div
                className="mt-0.5 flex items-center gap-1 text-3xs text-amber-600 dark:text-amber-400 ph-no-capture"
                title={`A rename applies to the environments shown when it is made — ${renameSkipsEnvs.join(', ')} keep${renameSkipsEnvs.length === 1 ? 's' : ''} ${serverAppSecret!.key}`}
              >
                <FaExclamationTriangle className="shrink-0" />
                <span className="truncate">
                  {renameSkipsEnvs.join(', ')} keep{renameSkipsEnvs.length === 1 ? 's' : ''}{' '}
                  {serverAppSecret!.key}
                </span>
              </div>
            )}
          </div>
        </div>
      </td>

      {columns.map((column) => {
        const { env } = column
        if (column.deleted) return <DeletedEnvCell key={env.id} column={column} />
        const clientEntry = clientByEnv.get(env.id) ?? { env, secret: null }
        const serverEntry = serverByEnv.get(env.id)

        // A shown env still decrypting: what it holds isn't known yet
        if (!column.checked) return <LoadingEnvCell key={env.id} envName={env.name} />

        return (
          <td key={env.id} className={clsx(GRID_CELL_BASE, 'align-top')}>
            <EnvValueCell
              rowId={clientAppSecret.id}
              entry={clientEntry}
              serverEntry={serverEntry}
              rowKey={clientAppSecret.key}
              keyIsStagedForDelete={stagedForDelete}
              updateType={updateValueType}
              sameAsProd={repeatsProd(clientEntry) ? (prodEntry!.env as EnvironmentType) : null}
              inRotatingGroup={isRotating}
              envRevealed={revealedEnvIds.has(env.id)}
              revealOnHover={revealOnHover}
              highlighted={highlightedEnvId === env.id}
              actionsMode={actionsMode}
              canUpdateSecrets={canUpdateSecrets}
              canDeleteSecrets={canDeleteSecrets}
              canCreateLockbox={canCreateLockbox}
              updateValue={updateValue}
              addValue={addEnvValue}
              deleteValue={deleteEnvValue}
              logReads={logReads}
            />
          </td>
        )
      })}

      <td className={clsx(GRID_CELL_BASE, GRID_TRAILING_CELL, GRID_ROW_BG)} {...NEW_ENV_CELL} />
    </tr>
  )
}

// What a row renders from each env value: compared field by field because
// every data publish hands rows fresh objects
const rowEntrySecretEqual = (a: SecretWithFlags | null | undefined, b: SecretWithFlags | null | undefined) => {
  if (!a || !b) return !a && !b
  return (
    a.id === b.id &&
    a.key === b.key &&
    (a.path || '/') === (b.path || '/') &&
    a.value === b.value &&
    a.type === b.type &&
    (a.comment ?? '') === (b.comment ?? '') &&
    areTagsAreSame(a.tags ?? [], b.tags ?? []) &&
    (a.stagedForDelete ?? false) === (b.stagedForDelete ?? false) &&
    (a.rotatingSecretId ?? null) === (b.rotatingSecretId ?? null) &&
    (a.override?.value ?? null) === (b.override?.value ?? null) &&
    (a.override?.isActive ?? null) === (b.override?.isActive ?? null)
  )
}

const rowEntriesEqual = (a: AppSecret['envs'] | undefined, b: AppSecret['envs'] | undefined) => {
  if (!a || !b) return !a && !b
  if (a.length !== b.length) return false
  for (let i = 0; i < a.length; i++) {
    if (a[i].env.id !== b[i].env.id) return false
    if (!rowEntrySecretEqual(a[i].secret, b[i].secret)) return false
  }
  return true
}

const areAppSecretRowsEqual = (prev: AppSecretRowProps, next: AppSecretRowProps) =>
  prev.index === next.index &&
  prev.depth === next.depth &&
  prev.isDuplicate === next.isDuplicate &&
  prev.selected === next.selected &&
  prev.selecting === next.selecting &&
  prev.toggleSelected === next.toggleSelected &&
  prev.revealOnHover === next.revealOnHover &&
  prev.revealedEnvIds === next.revealedEnvIds &&
  prev.highlightedEnvId === next.highlightedEnvId &&
  prev.actionsMode === next.actionsMode &&
  prev.canUpdateSecrets === next.canUpdateSecrets &&
  prev.canDeleteSecrets === next.canDeleteSecrets &&
  prev.canCreateLockbox === next.canCreateLockbox &&
  // Content-keyed by the grid, so a reference compare is enough
  prev.columns === next.columns &&
  prev.updateKey === next.updateKey &&
  prev.updateValueType === next.updateValueType &&
  prev.updateTags === next.updateTags &&
  prev.updateComment === next.updateComment &&
  prev.updateValue === next.updateValue &&
  prev.addEnvValue === next.addEnvValue &&
  prev.deleteEnvValue === next.deleteEnvValue &&
  prev.deleteKey === next.deleteKey &&
  prev.logReads === next.logReads &&
  prev.clientAppSecret.id === next.clientAppSecret.id &&
  prev.clientAppSecret.key === next.clientAppSecret.key &&
  rowEntriesEqual(prev.clientAppSecret.envs, next.clientAppSecret.envs) &&
  // The server copy drives the values' sealed lock, new/modified tints and the rename hint
  (prev.serverAppSecret?.key ?? null) === (next.serverAppSecret?.key ?? null) &&
  rowEntriesEqual(prev.serverAppSecret?.envs, next.serverAppSecret?.envs)

export const AppSecretRow = memo(AppSecretRowComponent, areAppSecretRowsEqual)
