'use client'

import {
  CSSProperties,
  DragEvent,
  Fragment,
  KeyboardEvent,
  PointerEvent,
  RefObject,
  memo,
  useRef,
  useState,
} from 'react'
import { Menu, Transition } from '@headlessui/react'
import clsx from 'clsx'
import {
  FaArrowLeft,
  FaArrowRight,
  FaCheckSquare,
  FaChevronDown,
  FaClock,
  FaDownload,
  FaEye,
  FaEyeSlash,
  FaMinusSquare,
  FaRegClone,
  FaRegSquare,
} from 'react-icons/fa'
import { FaGripVertical } from 'react-icons/fa6'
import { TbColumns, TbColumnsOff, TbFocusCentered } from 'react-icons/tb'
import { IconType } from 'react-icons'
import { EnvironmentSyncType, EnvironmentType } from '@/apollo/graphql'
import { Button } from '@/components/common/Button'
import { deletionStatus, isBeingDeleted } from '@/components/common/PendingDeletionList'
import Spinner from '@/components/common/Spinner'
import {
  CreateEnvironmentDialog,
  CreateEnvironmentDialogHandle,
} from '@/components/environments/CreateEnvironmentDialog'
import { ManageEnvironmentDialog } from '@/components/environments/ManageEnvironmentDialog'
import { envColor } from '@/utils/environment'
import { MENU_LIT, MENU_SURFACE } from '@/components/common/menuStyles'
import {
  COLUMN_MAX_PX,
  COLUMN_MIN_PX,
  GRID_DELETED_LANE,
  GridColumn,
  NEW_ENV_CELL,
  canMoveColumn,
} from './gridColumns'
import { envColumnId } from '../_hooks/useColumnWidths'
import { EnvSyncsMenu } from '@/components/syncing/EnvSyncsMenu'
import { EnvContents } from '@/utils/environmentClone'
import { EnvTabStrip, MoreEnvTabs } from './EnvTabs'

// Translucent + blur like the old thead; rows scroll underneath the sticky cells
export const GRID_HEADER_BG = 'bg-zinc-200/90 dark:bg-zinc-900/90 backdrop-blur-sm'
/** For the pinned corner and trailing cells, which env headers also scroll under sideways */
export const GRID_HEADER_BG_SOLID = 'bg-zinc-200 dark:bg-zinc-900'
/**
 * A header's top edge in a colour. A background from the cell's outer edge, not an inset shadow:
 * it runs under the cell's right border too, so neighbouring headers' edges meet with no gap
 */
export const topEdge = (color: string): CSSProperties => ({
  backgroundImage: `linear-gradient(${color}, ${color})`,
  backgroundSize: '100% 2px',
  backgroundRepeat: 'no-repeat',
  backgroundOrigin: 'border-box',
})
/** The key column's header has one as each env's has its colour: the grid's own grey */
export const KEY_TH_ACCENT =
  'bg-[linear-gradient(theme(colors.zinc.400),theme(colors.zinc.400))] bg-[length:100%_2px] bg-no-repeat bg-origin-border dark:bg-[linear-gradient(theme(colors.zinc.500),theme(colors.zinc.500))]'
/** The same grey for the line a column is resized by: an env's colour there would read as that env */
const RESIZE_LINE =
  'group-hover/resize:bg-zinc-400 group-focus-visible/resize:bg-zinc-400 dark:group-hover/resize:bg-zinc-500 dark:group-focus-visible/resize:bg-zinc-500'
export const TH_BASE =
  'sticky top-0 p-0 font-normal text-left align-middle border-b border-r border-neutral-500/20'
/** The grid sets data-hovered on an env header while a cell in its column is hovered */
const ENV_TH_HOVERED = 'data-[hovered]:bg-zinc-300 dark:data-[hovered]:bg-zinc-700'

const EnvMenuItem = ({
  icon: Icon,
  label,
  disabled,
  title,
  onClick,
}: {
  icon: IconType
  label: string
  disabled?: boolean
  /** Why it's disabled */
  title?: string
  onClick: () => void
}) => (
  <Menu.Item disabled={disabled}>
    {({ focus }) => (
      <button
        type="button"
        title={title}
        // Not the button's own disabled: that would drop the title saying why
        onClick={disabled ? undefined : onClick}
        className={clsx(
          'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left',
          focus && MENU_LIT,
          disabled && 'opacity-40'
        )}
      >
        <Icon className="shrink-0 text-2xs text-neutral-500" />
        {label}
      </button>
    )}
  </Menu.Item>
)

/** What a click on the only env shown does */
const restoreLabel = (restoreCount: number, envCount: number) =>
  restoreCount === envCount - 1 ? 'Show all environments' : 'Show the environments shown before'

const EnvColumnMenu = ({
  env,
  isolated,
  canIsolate,
  restore,
  hideLock,
  onSolo,
  onHide,
  allowReordering,
  canMoveLeft,
  canMoveRight,
  onMove,
  onExport,
  onClone,
}: {
  env: EnvironmentType
  /** The only env shown */
  isolated: boolean
  /** The app has other envs to hide */
  canIsolate: boolean
  /** What showing the others again does, once it's isolated */
  restore: string
  /** Why it can't be hidden, if it can't */
  hideLock?: string
  onSolo: (envId: string) => void
  onHide: (envId: string) => void
  allowReordering: boolean
  canMoveLeft: boolean
  canMoveRight: boolean
  onMove: (envId: string, direction: 'left' | 'right') => void
  onExport: (envId: string) => void
  /** Absent without permission to create environments */
  onClone?: (envId: string) => void
}) => (
  <Menu as="div" className="relative">
    <Menu.Button
      className="rounded p-1 text-neutral-500 hover:bg-zinc-300/60 hover:text-zinc-900 dark:hover:bg-zinc-700/60 dark:hover:text-zinc-100"
      title={`${env.name} options`}
    >
      <FaChevronDown className="text-3xs" />
    </Menu.Button>
    <Transition
      as={Fragment}
      enter="transition ease-out duration-100"
      enterFrom="transform opacity-0 scale-95"
      enterTo="transform opacity-100 scale-100"
      leave="transition ease-in duration-75"
      leaveFrom="transform opacity-100 scale-100"
      leaveTo="transform opacity-0 scale-95"
    >
      {/* Anchored into a portal so the table's scroll container can't clip it */}
      <Menu.Items
        anchor={{ to: 'bottom end', gap: 4 }}
        className={clsx('z-50 w-44 rounded-md p-1.5 text-xs focus:outline-none', MENU_SURFACE)}
      >
        {canIsolate && (
          <>
            {/* The same toggle as a click on the env's name */}
            <EnvMenuItem
              icon={isolated ? TbColumns : TbFocusCentered}
              label={isolated ? restore : `Show only ${env.name}`}
              onClick={() => onSolo(env.id)}
            />
            <EnvMenuItem
              icon={TbColumnsOff}
              label={`Hide ${env.name}`}
              disabled={Boolean(hideLock)}
              title={hideLock}
              onClick={() => onHide(env.id)}
            />
            <div className="my-1 border-t border-neutral-500/20" />
          </>
        )}
        {allowReordering && (
          <>
            <EnvMenuItem
              icon={FaArrowLeft}
              label="Move left"
              disabled={!canMoveLeft}
              onClick={() => onMove(env.id, 'left')}
            />
            <EnvMenuItem
              icon={FaArrowRight}
              label="Move right"
              disabled={!canMoveRight}
              onClick={() => onMove(env.id, 'right')}
            />
          </>
        )}
        <EnvMenuItem icon={FaDownload} label="Export as .env" onClick={() => onExport(env.id)} />
        {onClone && (
          <EnvMenuItem icon={FaRegClone} label="Clone environment" onClick={() => onClone(env.id)} />
        )}
      </Menu.Items>
    </Transition>
  </Menu>
)

export type RowSelection = { state: 'none' | 'some' | 'all'; onToggleAll: () => void }

type SecretsGridHeaderProps = {
  columns: GridColumn[]
  appId: string
  canCreateEnvironments: boolean
  allowReordering: boolean
  /** Envs holding undeployed changes: a closed tab says so */
  dirtyEnvIds: Set<string>
  /** Every live env the app has, shown or not */
  envCount: number
  /** With one env shown: how many other envs a click on its name brings back */
  restoreCount: number
  /** Every live env in column order, for the tabs */
  environments: EnvironmentType[]
  onToggle: (envId: string) => void
  onSolo: (envId: string) => void
  onShowAll: () => void
  onMove: (envId: string, direction: 'left' | 'right') => void
  /** A header dropped on another env's header, landing before or after it */
  onDrop: (envId: string, targetEnvId: string, after: boolean) => void
  onExport: (envId: string) => void
  /** Envs whose values are shown, and the switch for one env */
  revealedEnvIds: ReadonlySet<string>
  onToggleReveal: (envId: string) => void
  /** The key column's id for resizing (env columns use `envColumnId`) */
  keyColumnId: string
  /** Live width while dragging (applied to the table directly, without a render); null undoes it */
  onResizePreview: (columnId: string, px: number | null) => void
  /** Saves a column's width; null resets it to the default */
  onResize: (columnId: string, px: number | null) => void
  newEnvironmentRef: RefObject<CreateEnvironmentDialogHandle | null>
  /** What an env holds as deployed, for a new environment to copy */
  envContents: (envId: string) => EnvContents | null
  /** How much of what's shown is selected; absent when there's nothing to select */
  selection?: RowSelection
  /** Each env's syncs, shown in its column header */
  syncsByEnvId?: ReadonlyMap<string, EnvironmentSyncType[]>
  syncsHref?: string
  /** Opens an env that is scheduled for deletion: when it goes, and the way back */
  onOpenDeleted?: (envId: string) => void
}

type DropTarget = { envId: string; after: boolean }

const DropIndicator = ({ after }: { after: boolean }) => (
  <span
    aria-hidden
    className={clsx(
      // The grid's grey, as the resize line is: an env's colour here would read as that env
      // ...and from under the header's top edge down, which it then meets and doesn't cross
      'pointer-events-none absolute bottom-0 top-0.5 z-10 w-0.5 bg-zinc-400 dark:bg-zinc-500',
      after ? '-right-px' : '-left-px'
    )}
  />
)

/**
 * The grid's header row doubles as the environment tabs. With one env shown, its header holds
 * every env as a tab: the others are closed tabs to switch to, or to show alongside. With more
 * shown, each is a column whose name shows only it, and the closed ones fold into "+N more" at
 * the row's end. Hidden envs take no room in the grid.
 */
const SecretsGridHeaderBase = ({
  columns,
  appId,
  canCreateEnvironments,
  allowReordering,
  dirtyEnvIds,
  envCount,
  restoreCount,
  environments,
  onToggle,
  onSolo,
  onShowAll,
  onMove,
  onDrop,
  onExport,
  revealedEnvIds,
  onToggleReveal,
  keyColumnId,
  onResizePreview,
  onResize,
  newEnvironmentRef,
  envContents,
  selection,
  syncsByEnvId,
  syncsHref,
  onOpenDeleted,
}: SecretsGridHeaderProps) => {
  const checkedCount = columns.filter((c) => c.checked).length
  // Loading envs are shown too, only not editable yet
  const shownCount = columns.filter((c) => !c.deleted).length
  const isolated = shownCount === 1
  const canIsolate = envCount > 1
  // The one env shown holds every env as a tab; with more shown, the closed ones fold into one
  // tab, pinned at the row's end
  const tabStrip = isolated && canIsolate
  const closed = isolated
    ? []
    : environments.filter((env) => !columns.some((column) => column.env.id === env.id))

  // The key and env columns resize from a handle on their header's right edge
  const resizingRef = useRef(false)
  const clampWidth = (px: number) => Math.min(Math.max(px, COLUMN_MIN_PX), COLUMN_MAX_PX)
  const startResize = (e: PointerEvent<HTMLElement>, columnId: string) => {
    if (e.button !== 0) return
    // No text selection, and no tab drag from the header around it
    e.preventDefault()
    e.stopPropagation()
    resizingRef.current = true
    const handle = e.currentTarget
    const startX = e.clientX
    const startWidth = handle.closest('th')!.getBoundingClientRect().width
    let width = startWidth
    let frame = 0
    handle.setPointerCapture(e.pointerId)
    const move = (event: globalThis.PointerEvent) => {
      width = clampWidth(startWidth + event.clientX - startX)
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => onResizePreview(columnId, width))
    }
    const end = () => {
      cancelAnimationFrame(frame)
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', end)
      handle.removeEventListener('pointercancel', end)
      resizingRef.current = false
      if (Math.abs(width - startWidth) >= 1) onResize(columnId, width)
      // Nothing to save: the widths set on the table while dragging go back to the saved ones
      else onResizePreview(columnId, null)
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', end)
    handle.addEventListener('pointercancel', end)
  }
  const resizeByKey = (e: KeyboardEvent<HTMLElement>, columnId: string) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    const step = (e.shiftKey ? 64 : 16) * (e.key === 'ArrowLeft' ? -1 : 1)
    const width = e.currentTarget.closest('th')!.getBoundingClientRect().width
    onResize(columnId, clampWidth(width + step))
  }
  // A render helper, not a component: the handle must not remount mid-drag
  const renderResizeHandle = (columnId: string, label: string, className?: string) => (
    <span
      role="separator"
      aria-orientation="vertical"
      aria-label={`Resize ${label}`}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      className={clsx(
        'group/resize absolute inset-y-0 right-0 z-10 flex w-2 cursor-col-resize touch-none justify-end focus:outline-none',
        className
      )}
      onPointerDown={(e) => startResize(e, columnId)}
      onDoubleClick={() => onResize(columnId, null)}
      onKeyDown={(e) => resizeByKey(e, columnId)}
    >
      {/* From under the header's top edge down: the line meets it and doesn't cross it */}
      <span className={clsx('mt-0.5 w-0.5 transition-colors', RESIZE_LINE)} />
    </span>
  )

  // Env headers drag like tabs to reorder the columns. Refs carry the drag between events
  // (dragover can fire before a re-render); state only drives the visuals.
  const [draggedEnvId, setDraggedEnvId] = useState<string | null>(null)
  const [dropTarget, setDropTarget] = useState<DropTarget | null>(null)
  const draggedRef = useRef<string | null>(null)
  const dropTargetRef = useRef<DropTarget | null>(null)
  const endDrag = () => {
    draggedRef.current = null
    dropTargetRef.current = null
    setDraggedEnvId(null)
    setDropTarget(null)
  }
  const dragProps = (envId: string) =>
    allowReordering
      ? {
          draggable: true,
          onDragStart: (e: DragEvent<HTMLElement>) => {
            if (resizingRef.current) {
              e.preventDefault()
              return
            }
            e.dataTransfer.effectAllowed = 'move'
            // Firefox only starts a drag that carries data
            e.dataTransfer.setData('text/plain', envId)
            draggedRef.current = envId
            setDraggedEnvId(envId)
          },
          onDragOver: (e: DragEvent<HTMLElement>) => {
            if (!draggedRef.current) return
            e.preventDefault()
            e.dataTransfer.dropEffect = 'move'
            const rect = e.currentTarget.getBoundingClientRect()
            const after = e.clientX > rect.left + rect.width / 2
            const current = dropTargetRef.current
            if (current?.envId === envId && current.after === after) return
            dropTargetRef.current = { envId, after }
            setDropTarget(dropTargetRef.current)
          },
          onDrop: (e: DragEvent<HTMLElement>) => {
            e.preventDefault()
            const dragged = draggedRef.current
            const target = dropTargetRef.current
            if (dragged && target) onDrop(dragged, target.envId, target.after)
            endDrag()
          },
          onDragEnd: endDrag,
        }
      : {}
  const dropIndicatorFor = (envId: string) =>
    dropTarget?.envId === envId && draggedEnvId && draggedEnvId !== envId ? (
      <DropIndicator after={dropTarget.after} />
    ) : null

  return (
    <thead>
      <tr>
        <th className={clsx(TH_BASE, GRID_HEADER_BG_SOLID, KEY_TH_ACCENT, 'left-0 z-40')}>
          {/* The right side is left free for the scroll-back button (GridScrollControls) */}
          {/* The label starts where the keys do: past the rows' left border, padding, row-number gutter and gap */}
          <div className="group/keys relative flex h-9 items-center pl-[calc(1rem+1px+var(--row-gutter,0.9rem))] pr-2">
            {selection && (
              <button
                type="button"
                role="checkbox"
                aria-checked={selection.state === 'some' ? 'mixed' : selection.state === 'all'}
                aria-label="Select every secret shown"
                title={selection.state === 'none' ? 'Select all' : 'Clear the selection'}
                onClick={selection.onToggleAll}
                className={clsx(
                  // Over the rows' checkboxes, with the same reach into the padding either side
                  'absolute left-px flex h-full w-[calc(1rem+var(--row-gutter,0.9rem))] items-center justify-center text-xs text-neutral-500 transition-opacity',
                  selection.state === 'none' &&
                    'opacity-0 focus-visible:opacity-100 group-hover/keys:opacity-100'
                )}
              >
                {selection.state === 'all' ? (
                  <FaCheckSquare className="text-emerald-500" />
                ) : selection.state === 'some' ? (
                  <FaMinusSquare className="text-emerald-500" />
                ) : (
                  <FaRegSquare />
                )}
              </button>
            )}
            {/* A phone paging through its envs has their ‹ › buttons here instead */}
            <span className="text-2xs font-medium uppercase tracking-wide text-neutral-500 2xl:text-xs [[data-paged]_&]:invisible">
              key
            </span>
          </div>
          {renderResizeHandle(keyColumnId, 'the key column')}
        </th>

        {columns.map((column, index) => {
          const { env } = column
          const color = envColor(env)

          if (column.deleted) {
            const beingDeleted = isBeingDeleted(column.deleted)
            return (
              <th
                key={env.id}
                data-env-column=""
                data-deleted={beingDeleted ? 'deleting' : 'scheduled'}
                className={clsx(TH_BASE, GRID_HEADER_BG, ENV_TH_HOVERED, 'z-20')}
              >
                <button
                  type="button"
                  onClick={() => onOpenDeleted?.(env.id)}
                  title={`${env.name}: ${deletionStatus(column.deleted)}`}
                  aria-label={`${env.name}: ${deletionStatus(column.deleted)}`}
                  className={clsx(
                    'flex h-9 w-full flex-col items-center justify-center gap-0.5 px-0.5 transition-colors hover:bg-zinc-300/60 dark:hover:bg-zinc-700/60',
                    GRID_DELETED_LANE
                  )}
                >
                  {/* As where apps are listed: a red clock while it waits for its date, an amber spinner once it is being deleted */}
                  {beingDeleted ? (
                    <Spinner size="xs" color="amber" />
                  ) : (
                    <FaClock className="h-3.5 w-3.5 text-red-500" />
                  )}
                  <span className="w-full overflow-hidden [mask-image:linear-gradient(to_right,#000_calc(100%_-_8px),transparent)]">
                    <span
                      className={clsx(
                        'mx-auto block w-max max-w-full whitespace-nowrap text-3xs line-through',
                        beingDeleted ? 'text-amber-500' : 'text-red-500'
                      )}
                    >
                      {env.name}
                    </span>
                  </span>
                </button>
              </th>
            )
          }

          // A shown env still decrypting: a slim place until it can be edited
          if (!column.checked) {
            return (
              <th
                key={env.id}
                data-env-column=""
                title={`Loading ${env.name}…`}
                className={clsx(TH_BASE, GRID_HEADER_BG, 'z-20')}
              >
                <div className="flex h-9 flex-col items-center justify-center gap-1 px-0.5">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-neutral-500/40" />
                  <span className="w-full overflow-hidden [mask-image:linear-gradient(to_right,#000_calc(100%_-_8px),transparent)]">
                    <span className="mx-auto block w-max max-w-full whitespace-nowrap text-3xs text-neutral-500">
                      {env.name}
                    </span>
                  </span>
                </div>
              </th>
            )
          }

          const revealed = revealedEnvIds.has(env.id)
          const hideLock = isolated ? 'At least one environment stays shown' : undefined

          // The env's tools: in its column's header, or beside its name as the open tab
          const syncs = syncsHref && (syncsByEnvId?.get(env.id)?.length ?? 0) > 0 && (
            <EnvSyncsMenu
              envName={env.name}
              syncs={syncsByEnvId!.get(env.id)!}
              manageHref={syncsHref}
            />
          )
          const reveal = (
            <Button
              type="button"
              variant="ghost"
              classString="h-7"
              icon={revealed ? FaEyeSlash : FaEye}
              title={`${revealed ? 'Mask' : 'Reveal'} ${env.name}'s values`}
              aria-label={`${revealed ? 'Mask' : 'Reveal'} ${env.name}'s values`}
              aria-pressed={revealed}
              onClick={() => onToggleReveal(env.id)}
            />
          )
          // For everyone, as its members list is: the dialog gates rename, colour and delete itself
          const manage = <ManageEnvironmentDialog environment={env} buttonVariant="ghost" />
          // Always shown: it's where the column's options (move, export, clone) live
          const menu = (
            <EnvColumnMenu
              env={env}
              isolated={isolated}
              canIsolate={canIsolate}
              restore={restoreLabel(restoreCount, envCount)}
              hideLock={hideLock}
              onSolo={onSolo}
              onHide={onToggle}
              allowReordering={allowReordering}
              canMoveLeft={canMoveColumn(columns, index, 'left')}
              canMoveRight={canMoveColumn(columns, index, 'right')}
              onMove={onMove}
              onExport={onExport}
              onClone={
                canCreateEnvironments
                  ? (envId) => newEnvironmentRef.current?.openModal({ cloneFromId: envId })
                  : undefined
              }
            />
          )

          return (
            <th
              key={env.id}
              data-env-column=""
              data-checked=""
              className={clsx(
                TH_BASE,
                GRID_HEADER_BG,
                // One env shown, the header is its tab bar: pointing at a cell lights up nothing
                !tabStrip && ENV_TH_HOVERED,
                'z-20',
                allowReordering && !tabStrip && 'cursor-grab active:cursor-grabbing',
                draggedEnvId === env.id && 'opacity-50'
              )}
              // The env's color as a tab accent along the top edge; the strip's open tab carries it
              style={tabStrip ? undefined : topEdge(color)}
              {...(tabStrip ? {} : dragProps(env.id))}
            >
              {dropIndicatorFor(env.id)}
              {/* None on a phone, where an env takes the room the key leaves */}
              {renderResizeHandle(
                envColumnId(env.id, checkedCount === 1),
                env.name,
                'max-md:hidden'
              )}
              {/* A size container, so the sync icons can step down in a narrow column */}
              <div
                className={clsx(
                  'group/env flex h-9 items-center gap-1.5 [container-type:inline-size]',
                  tabStrip ? 'pr-2' : 'px-2'
                )}
              >
                {allowReordering && !tabStrip && (
                  <FaGripVertical
                    aria-hidden
                    title="Drag to reorder"
                    className="-ml-1 -mr-0.5 shrink-0 text-2xs text-neutral-500/60 opacity-0 transition-opacity group-hover/env:opacity-100"
                  />
                )}
                {/* No color dot: the column's top edge already carries the env's color */}
                {tabStrip ? (
                  <EnvTabStrip
                    environments={environments}
                    activeId={env.id}
                    restoreTitle={restoreLabel(restoreCount, envCount)}
                    onRestore={() => onSolo(env.id)}
                    activeTools={
                      <>
                        {syncs}
                        {reveal}
                        {manage}
                        {menu}
                      </>
                    }
                    onShowOnly={onSolo}
                    onToggle={onToggle}
                    onShowAll={onShowAll}
                    dirtyEnvIds={dirtyEnvIds}
                  />
                ) : (
                  <>
                    {!isolated ? (
                      <button
                        type="button"
                        onClick={(e) =>
                          // A shift-click hides it, as it shows a closed tab alongside
                          e.shiftKey || e.metaKey || e.ctrlKey ? onToggle(env.id) : onSolo(env.id)
                        }
                        title={`Show only ${env.name} · Shift-click to hide it`}
                        className="group/name flex min-w-0 items-center gap-1.5 rounded px-1 py-0.5 transition-colors hover:bg-zinc-300/60 dark:hover:bg-zinc-700/60"
                      >
                        <span className="truncate text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                          {env.name}
                        </span>
                        <TbFocusCentered className="shrink-0 text-xs text-neutral-500 opacity-0 transition-opacity group-hover/name:opacity-100 group-focus-visible/name:opacity-100" />
                      </button>
                    ) : (
                      <span className="truncate px-1 text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                        {env.name}
                      </span>
                    )}
                    {syncs}
                    <div className="ml-auto flex shrink-0 items-center">
                      <div className="flex items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover/env:opacity-100">
                        {/* Takes room only while shown, and none in a column too narrow for it and the menu */}
                        <div className="hidden w-0 overflow-hidden focus-within:w-auto group-hover/env:w-auto [@container_(min-width:8.5rem)]:block">
                          {reveal}
                        </div>
                        {manage}
                      </div>
                      {menu}
                    </div>
                  </>
                )}
              </div>
            </th>
          )
        })}

        {/* After the last env, like a browser's new-tab button; the whole column opens it */}
        <th
          className={clsx(
            TH_BASE,
            'z-20 border-l !border-r-0 max-md:hidden',
            closed.length > 0
              ? // Pinned to the view's right edge, over the columns that scroll under it
                clsx('right-0 z-30', GRID_HEADER_BG_SOLID)
              : clsx(GRID_HEADER_BG, canCreateEnvironments && 'cursor-pointer')
          )}
          data-pinned={closed.length > 0 ? '' : undefined}
          {...(canCreateEnvironments && closed.length === 0 ? NEW_ENV_CELL : {})}
        >
          {(closed.length > 0 || canCreateEnvironments) && (
            <div className="flex h-9 items-center gap-0.5 px-1">
              {closed.length > 0 && (
                <MoreEnvTabs
                  environments={closed}
                  onToggle={onToggle}
                  onShowAll={onShowAll}
                  dirtyEnvIds={dirtyEnvIds}
                />
              )}
              {canCreateEnvironments && (
                <CreateEnvironmentDialog
                  ref={newEnvironmentRef}
                  appId={appId}
                  contentsOf={envContents}
                  compact={closed.length > 0}
                />
              )}
            </div>
          )}
        </th>
      </tr>
    </thead>
  )
}

export const SecretsGridHeader = memo(SecretsGridHeaderBase)
