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
import { useEffect, useMemo, useRef, useState, memo } from 'react'
import { Button } from '@/components/common/Button'
import { TagsDialog } from '@/components/environments/secrets/TagsDialog'
import { CommentDialog } from '@/components/environments/secrets/CommentDialog'
import { LabelFrom } from '@/components/environments/secrets/menuLabels'
import { areTagsAreSame } from '@/utils/tags'
import { TagAcross, tagsAcross } from '@/utils/appSecrets'
import { EnvEntry, EnvValueCell, SecretWithFlags, focusNextGridField } from './EnvValueCell'
import {
  GRID_CELL_BASE,
  GRID_KEY_CELL,
  GRID_KEY_ROW_HOVER,
  GRID_ROW_BG,
  GRID_TRAILING_CELL,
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
  LONG_PRESS_FIELD,
  PAGING_INPUT,
  focusOnTap,
  useCellMenu,
  useContextMenuOpener,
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
  /** Envs whose values are shown, from their header menus or "Reveal all" */
  revealedEnvIds: ReadonlySet<string>
  /** Its values are shown, from the selection's reveal */
  revealed: boolean
  /** Env whose value cell should flash (deep links) */
  highlightedEnvId: string | null
  /** Base app-level permissions, computed once by the grid */
  canUpdateSecrets: boolean
  canDeleteSecrets: boolean
  canCreateLockbox: boolean
  updateKey: (id: string, key: string) => void
  /** One env's value type: values of one key can differ in type */
  updateValueType: (id: string, envId: string, type: ApiSecretTypeChoices) => void
  /** Tags and comments by env id: each env's value has its own */
  updateTags: (id: string, byEnv: Record<string, SecretTagType[]>) => void
  updateComment: (id: string, byEnv: Record<string, string>) => void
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
  revealedEnvIds,
  revealed,
  highlightedEnvId,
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
  // The key's buttons (tags and comment dialogs) mount on first hover/focus, like the values'
  const [keyRailMounted, setKeyRailMounted] = useState(false)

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

  const stagedForDelete =
    checkedEntries.length > 0 &&
    checkedEntries.every((entry) => (entry.secret as SecretWithFlags).stagedForDelete)

  // Each value has its own tags and comment. The key's marks and dialogs cover the values shown,
  // less those staged for delete (all of them, read-only, once the whole key is)
  const annotatedEntries = stagedForDelete
    ? checkedEntries
    : checkedEntries.filter((entry) => !(entry.secret as SecretWithFlags).stagedForDelete)
  const keyTags = tagsAcross(
    annotatedEntries.map((entry) => ({ envId: entry.env.id!, tags: entry.secret!.tags ?? [] }))
  )
  const hasComment = annotatedEntries.some((entry) => (entry.secret!.comment ?? '') !== '')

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
  const hiddenEnvNames = clientAppSecret.envs
    .filter(
      (entry) =>
        entry.secret && !columns.some((column) => column.checked && column.env.id === entry.env.id)
    )
    .map((entry) => entry.env.name!)
  const inHiddenEnvs = hiddenEnvNames.length > 0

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
  const keyContextMenu = useContextMenuOpener(keyMenu, keyInputRef, keyMoreRef)
  const keyFieldRef = useRef<HTMLDivElement>(null)
  // Inside the key field, its marks and buttons sit over the key's end, by their measured widths:
  // at rest a long key fades out under the marks, and while editing it stops short of the buttons
  const keyMarksRef = useRef<HTMLDivElement>(null)
  const keyRailRef = useRef<HTMLDivElement>(null)
  const keyRailButtonsRef = useRef<HTMLSpanElement>(null)
  useWidthVar('--marks', keyMarksRef, keyFieldRef, true)
  useWidthVar('--rail', keyRailRef, keyFieldRef, keyRailMounted)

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

  // Tags and comment across the values shown, in the key's buttons and its menu. Each value's own
  // are in its menu
  const keyActions = (labelFrom: LabelFrom) =>
    annotatedEntries.length > 0 && (
      <>
        <TagsDialog
          secretName={clientAppSecret.key}
          values={annotatedEntries.map((entry) => ({
            env: entry.env,
            tags: entry.secret!.tags ?? [],
          }))}
          onChange={(byEnv) => updateTags(clientAppSecret.id, byEnv)}
          disabled={stagedForDelete || !userCanUpdateSecrets}
          keptEnvNames={hiddenEnvNames}
          labelFrom={labelFrom}
          size="sm"
        />
        {/* Offered to read-only roles too: the dialog is where a comment is read */}
        {!stagedForDelete && (
          <CommentDialog
            secretName={clientAppSecret.key}
            values={annotatedEntries.map((entry) => ({
              env: entry.env,
              comment: entry.secret!.comment ?? '',
            }))}
            onChange={(byEnv) => updateComment(clientAppSecret.id, byEnv)}
            userCanUpdateSecrets={userCanUpdateSecrets}
            keptEnvNames={hiddenEnvNames}
            labelFrom={labelFrom}
            size="sm"
          />
        )}
      </>
    )

  // A tag on every value shown is solid, one on only some is fainter: a small ring renders badly
  // on low-resolution screens
  const tagMark = ({ tag, envIds }: TagAcross, className: string) =>
    envIds.length === annotatedEntries.length ? (
      <FaCircle key={tag.id} className={className} color={tag.color} />
    ) : (
      <FaCircle key={tag.id} className={clsx(className, 'opacity-40')} color={tag.color} />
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
                ? // Red only once the grid marks empty keys: after a deploy was refused for one
                  'ring-zinc-500 focus-within:ring-1 [[data-mark-empty-keys]_&]:ring-1 [[data-mark-empty-keys]_&]:ring-red-500'
                : isDuplicate
                  ? 'ring-1 ring-amber-500'
                  : 'ring-zinc-500 focus-within:ring-1'
            )}
            ref={keyFieldRef}
            onMouseEnter={() => setKeyRailMounted(true)}
            onFocus={() => setKeyRailMounted(true)}
            onClick={focusOnTap(keyInputRef)}
            {...keyContextMenu}
          >
            <input
              ref={keyInputRef}
              disabled={stagedForDelete || !userCanUpdateSecrets}
              className={clsx(
                KEY_INPUT_STYLE,
                LONG_PRESS_FIELD,
                PAGING_INPUT,
                tintFade(stagedForDelete || secretIsNew || modified),
                keyTextColor,
                // Medium weight + slight tracking keep JetBrains Mono legible at 12px
                'font-medium tracking-wide',
                'pr-1 group-focus-within/key:pr-[calc(var(--rail,0px)+0.25rem)]',
                // A mask, not a fill behind the marks: a tinted row keeps its tint under them.
                // Editing, none: moving right brings the key's end into view
                '[mask-image:linear-gradient(to_right,#000_calc(100%_-_var(--marks,0px)_-_1.25rem),transparent_calc(100%_-_var(--marks,0px)_-_0.5rem))] group-focus-within/key:[mask-image:none]'
              )}
              value={clientAppSecret.key}
              onChange={handleUpdateKey}
              onBlur={() => {
                // Back to the key's start once editing ends
                if (keyInputRef.current) keyInputRef.current.scrollLeft = 0
              }}
              onKeyDown={(e) => {
                // Skip the key's buttons, like the single-env key field
                if (e.key === 'Tab' && !e.shiftKey && focusNextGridField(e.currentTarget))
                  e.preventDefault()
              }}
              title={isDuplicate ? 'Another secret uses this key in the same environment' : undefined}
            />

            {/* On the key's line, however tall the row */}
            <div
              ref={keyMarksRef}
              className="pointer-events-none absolute right-1 top-0 flex h-9 items-center gap-1 text-2xs opacity-100 group-focus-within/key:opacity-0 group-hover/key:opacity-0"
            >
              <div className="flex items-center gap-0.5">
                {keyTags.map((across) => tagMark(across, 'text-[8px]'))}
              </div>
              {hasComment && <FaHashtag className="text-emerald-500" />}
            </div>

            {/* Inside the key field, where its tag and comment marks sit; the rest in its menu. As
                wide as the field, it measures it: a narrow key column keeps only ⋯ */}
            {keyRailMounted && (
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
                  <span
                    ref={keyRailButtonsRef}
                    className="hidden items-center gap-px [@container_(min-width:12rem)]:flex"
                  >
                    {keyActions('never')}
                  </span>
                  {/* Too narrow for tags and comment: their marks stay, beside ⋯ */}
                  {(keyTags.length > 0 || hasComment) && (
                    <span
                      aria-hidden
                      className="flex items-center gap-1 px-1 text-2xs [@container_(min-width:12rem)]:hidden"
                    >
                      <span className="flex items-center gap-0.5">
                        {keyTags.slice(0, 4).map((across) => tagMark(across, 'text-[7px]'))}
                      </span>
                      {hasComment && <FaHashtag className="text-emerald-500" />}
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
                      keyMenu.place
                        ? keyMenu.close()
                        : keyMenu.openFrom(keyMoreRef.current!, keyRailButtonsRef.current)
                    }
                  >
                    <span className="flex h-5 items-center">
                      <FaEllipsisH />
                    </span>
                  </Button>
                </div>
              </div>
            )}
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
              {/* For a key column too narrow to show them beside ⋯, or a right-click */}
              {!keyMenu.place?.railShown && keyActions('always')}
              {userCanDeleteSecrets && (
                <>
                  <CellMenuDivider />
                  <CellMenuItem
                    icon={stagedForDelete ? FaUndo : FaTrashAlt}
                    label={
                      stagedForDelete
                        ? 'Restore secret'
                        : !inHiddenEnvs
                          ? 'Delete secret'
                          : checkedColumns.length === 1
                            ? `Delete from ${checkedColumns[0].env.name}`
                            : 'Delete from shown environments'
                    }
                    onClick={() => deleteKey(clientAppSecret.id)}
                    danger
                  />
                </>
              )}
            </CellMenu>

            {renameSkipsEnvs.length > 0 && (
              <div
                className="mt-0.5 flex items-center gap-1 text-3xs text-amber-600 dark:text-amber-400 ph-no-capture"
                title={`A rename applies to the environments shown when it is made — ${renameSkipsEnvs.join(', ')} keep${renameSkipsEnvs.length === 1 ? 's' : ''} ${serverAppSecret!.key}`}
              >
                <FaExclamationTriangle className="shrink-0" />
                <span className="truncate">
                  {`${renameSkipsEnvs.join(', ')} keep${renameSkipsEnvs.length === 1 ? 's' : ''} ${serverAppSecret!.key}`}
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
              updateTags={updateTags}
              updateComment={updateComment}
              sameAsProd={repeatsProd(clientEntry) ? (prodEntry!.env as EnvironmentType) : null}
              inRotatingGroup={isRotating}
              envRevealed={revealed || revealedEnvIds.has(env.id)}
              highlighted={highlightedEnvId === env.id}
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
  prev.revealedEnvIds === next.revealedEnvIds &&
  prev.revealed === next.revealed &&
  prev.highlightedEnvId === next.highlightedEnvId &&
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
