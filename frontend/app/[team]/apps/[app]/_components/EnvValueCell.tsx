'use client'

import { ApiSecretTypeChoices, EnvironmentType, SecretType } from '@/apollo/graphql'
import { Switch } from '@headlessui/react'
import clsx from 'clsx'
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  FaCheckCircle,
  FaCompressArrowsAlt,
  FaCopy,
  FaEllipsisH,
  FaExpandArrowsAlt,
  FaEye,
  FaEyeSlash,
  FaLock,
  FaTrashAlt,
  FaUndo,
} from 'react-icons/fa'
import { Button } from '@/components/common/Button'
import CopyButton from '@/components/common/CopyButton'
import { MaskedTextarea } from '@/components/common/MaskedTextarea'
import { HistoryDialog } from '@/components/environments/secrets/HistoryDialog'
import { OverrideDialog } from '@/components/environments/secrets/OverrideDialog'
import { ShareSecretDialog } from '@/components/environments/secrets/ShareSecretDialog'
import { TypeSelector } from '@/components/environments/secrets/TypeSelector'
import { ReferenceAutocompleteDropdown } from '@/components/secrets/ReferenceAutocompleteDropdown'
import { SecretReferenceHighlight } from '@/components/secrets/SecretReferenceHighlight'
import { useSecretReferenceAutocomplete } from '@/hooks/useSecretReferenceAutocomplete'
import { envColor } from '@/utils/environment'
import { toggleBooleanKeepingCase } from '@/utils/secrets'
import { STATUS_CELL_STYLES, STATUS_FLASH_STYLES, SecretCellStatus, tintFade } from './cellStatus'
import { GRID_TRAY } from './gridColumns'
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
import { toast } from 'react-toastify'
import { MissingCell } from './MissingCell'
import { SetUpCell, useGroupSetUp } from './GroupSetUp'

export type SecretWithFlags = SecretType & { stagedForDelete?: boolean }

export type EnvEntry = {
  env: Partial<EnvironmentType>
  secret: SecretWithFlags | null
}

/**
 * Tab order through the grid like the single-env editor: key → each value in
 * the row → the next row's key. Returns false when there's nowhere to go, so
 * the browser's default applies.
 */
export const focusNextGridField = (from: HTMLElement): boolean => {
  const FIELDS = 'td input:not([disabled]), td textarea:not([disabled])'
  const row = from.closest('tr')
  if (!row) return false
  const fields = Array.from(row.querySelectorAll<HTMLElement>(FIELDS))
  let next: HTMLElement | null | undefined = fields[fields.indexOf(from) + 1]
  // Group headers, folders and dynamic keys have no fields — skip past them
  for (let sibling = row.nextElementSibling; !next && sibling; sibling = sibling.nextElementSibling) {
    next = sibling.querySelector<HTMLElement>(FIELDS)
  }
  if (!next) return false
  next.focus()
  return true
}

// Transparent and square: the cell itself is the field (FIELD_FILL)
const INPUT_BASE_STYLE =
  'w-full font-mono custom bg-transparent transition ease ph-no-capture text-2xs 2xl:text-xs'

// The whole cell lights up as the field on hover and focus; the menu rises from its top edge
const FIELD_FILL =
  'group-hover/cell:bg-zinc-200 group-focus-within/cell:bg-zinc-200 dark:group-hover/cell:bg-zinc-700 dark:group-focus-within/cell:bg-zinc-700 ring-inset ring-zinc-500 group-focus-within/cell:ring-1'

export type EnvValueCellProps = {
  rowId: string
  entry: EnvEntry
  serverEntry?: EnvEntry
  /** The row's current key (autocomplete, share and override labels) */
  rowKey: string
  keyIsStagedForDelete: boolean
  /** The production env whose value this one repeats, if it does */
  sameAsProd: EnvironmentType | null
  /** Rows owned by a rotation label missing values "Add static value" */
  inRotatingGroup: boolean
  /** This env's values are shown, from its header menu or "Reveal all" */
  envRevealed: boolean
  revealOnHover: boolean
  /** Deep-link / jump target: scroll into view and flash */
  highlighted: boolean
  /** Where the value's actions show (?actions=) */
  actionsMode: CellActionsMode
  canUpdateSecrets: boolean
  canDeleteSecrets: boolean
  canCreateLockbox: boolean
  updateValue: (rowId: string, envId: string, value: string) => void
  /** This value's type: a key's values can differ in type from one env to the next */
  updateType: (rowId: string, envId: string, type: ApiSecretTypeChoices) => void
  addValue: (rowId: string, env: EnvironmentType) => void
  deleteValue: (rowId: string, env: EnvironmentType) => void
  /** Logs reveals of saved values (one mutation shared by the grid) */
  logReads: (ids: string[]) => void
}

/**
 * One environment's value for a key, edited in place — the single-env value
 * editor (reveal, copy, multi-line expand, boolean switch, references,
 * history, personal override, share) rendered as a grid cell.
 */
const EnvValueCellBase = ({
  rowId,
  entry,
  serverEntry,
  rowKey,
  keyIsStagedForDelete,
  sameAsProd,
  inRotatingGroup,
  envRevealed,
  revealOnHover,
  highlighted,
  actionsMode,
  canUpdateSecrets,
  canDeleteSecrets,
  canCreateLockbox,
  updateValue,
  updateType,
  addValue,
  deleteValue,
  logReads,
}: EnvValueCellProps) => {
  const secret = entry.secret
  const serverSecret = serverEntry?.secret ?? null
  const env = entry.env as EnvironmentType
  // In a rotating group not set up in this env, the empty cell sets it up instead
  const groupSetUp = useGroupSetUp(secret === null ? env.id : undefined)

  const isNew = secret !== null && serverSecret === null
  const isSealedAndSaved = serverSecret?.type === ApiSecretTypeChoices.Sealed
  const isConfig = secret?.type === ApiSecretTypeChoices.Config
  const isRotating = Boolean(secret?.rotatingSecretId)
  const stagedForDelete = Boolean(secret?.stagedForDelete) || keyIsStagedForDelete
  const value = secret?.value ?? ''
  const isBoolean = secret !== null && !isSealedAndSaved && ['true', 'false'].includes(value.toLowerCase())
  const isMultiLine = value.includes('\n')
  // Each value has its own type: a change to that alone is a change to the value
  const valueModified =
    !isNew &&
    secret !== null &&
    serverSecret !== null &&
    (serverSecret.value !== value || serverSecret.type !== secret.type)

  // Rotation owns the value; a brand-new value is always editable by whoever added it
  const userCanUpdate = !isRotating && (canUpdateSecrets || isNew)
  const userCanDelete = !isRotating && (canDeleteSecrets || isNew)

  const [isRevealed, setIsRevealed] = useState<boolean>(() => {
    if (isNew) return true
    if (isSealedAndSaved) return false
    if (isConfig) return true
    return value === ''
  })
  const [expanded, setExpanded] = useState(false)
  // The tray's dialogs mount on first hover/focus — every idle cell carrying
  // history/override/share dialogs makes large grids slow to render
  const [trayMounted, setTrayMounted] = useState(false)
  // Set by "Add value" so the new value's field takes focus once it renders
  const focusValueRef = useRef(false)

  const revealValue = () => {
    if (isSealedAndSaved || !secret) return
    setIsRevealed(true)
    if (serverSecret) logReads([serverSecret.id])
  }

  const toggleReveal = () => {
    if (isSealedAndSaved) return
    isRevealed ? setIsRevealed(false) : revealValue()
  }

  // Booleans are always revealed (the switch shows the value)
  useEffect(() => {
    if (isBoolean) setIsRevealed(true)
  }, [isBoolean])

  // The env's reveal/mask, acting only on actual toggles so mount-time rules stand
  const prevEnvRevealedRef = useRef(envRevealed)
  useEffect(() => {
    if (prevEnvRevealedRef.current === envRevealed) return
    prevEnvRevealedRef.current = envRevealed
    if (isSealedAndSaved) return
    if (isConfig) setIsRevealed(true)
    else if (!isBoolean || envRevealed) setIsRevealed(envRevealed)
  }, [envRevealed, isBoolean, isConfig, isSealedAndSaved])

  // Once deployed, a new value masks again as it would on a fresh load
  const wasNewRef = useRef(isNew)
  useEffect(() => {
    if (wasNewRef.current && !isNew) setIsRevealed(isConfig || isBoolean || envRevealed)
    wasNewRef.current = isNew
  }, [isNew, isConfig, isBoolean, envRevealed])

  // A value saved elsewhere that reaches a cell with none is masked, as on a fresh load: the cell
  // was open only because it was empty. While an unsaved edit covers it, that waits for the edit.
  // A layout effect, so the mask is on before the browser paints the value
  const savedValue = serverSecret?.value ?? ''
  const savedId = serverSecret?.id
  const prevSavedValueRef = useRef(savedValue)
  const prevValueRef = useRef(value)
  const arrivedUnseenRef = useRef(false)
  useLayoutEffect(() => {
    const typedHere = prevValueRef.current === value
    prevValueRef.current = value
    if (prevSavedValueRef.current === '' && savedValue !== '') arrivedUnseenRef.current = true
    prevSavedValueRef.current = savedValue
    if (!arrivedUnseenRef.current || value !== savedValue) return
    arrivedUnseenRef.current = false
    if (isSealedAndSaved) return
    setIsRevealed(isConfig || isBoolean || envRevealed)
    // Shown at once in a revealed env: that is a read, unless it is what was typed in this cell
    if (envRevealed && !typedHere && savedId) logReads([savedId])
  }, [savedValue, savedId, value, isConfig, isBoolean, envRevealed, isSealedAndSaved, logReads])

  // Type toggles: config reveals, anything else masks (booleans stay revealed)
  const prevTypeRef = useRef(secret?.type)
  useEffect(() => {
    const nextType = secret?.type
    const prevType = prevTypeRef.current
    prevTypeRef.current = nextType
    if (prevType == null || nextType == null || prevType === nextType || isSealedAndSaved) return
    if (nextType === ApiSecretTypeChoices.Config) setIsRevealed(true)
    else if (!isBoolean) setIsRevealed(false)
  }, [secret?.type, isSealedAndSaved, isBoolean])

  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const menu = useCellMenu()
  const moreRef = useRef<HTMLButtonElement>(null)
  const contextMenu = useContextMenuOpener(menu, textareaRef)
  const rootRef = useRef<HTMLDivElement>(null)
  const { selected, select } = useSelectedCell(rootRef, actionsMode === 'focus')
  const railRef = useRef<HTMLDivElement>(null)
  useWidthVar('--rail', railRef, rootRef, actionsMode === 'inline' && trayMounted)

  useEffect(() => {
    if (secret && focusValueRef.current) {
      focusValueRef.current = false
      textareaRef.current?.focus()
    }
  }, [secret])

  const handleValueChange = useCallback(
    (next: string) => {
      if (isSealedAndSaved) return
      updateValue(rowId, env.id, next)
      if (next.includes('\n')) setExpanded(true)
    },
    [updateValue, rowId, env.id, isSealedAndSaved]
  )

  const autocomplete = useSecretReferenceAutocomplete({
    value,
    isRevealed,
    textareaRef,
    onChange: handleValueChange,
    currentSecretKey: rowKey,
    envId: env.id,
    path: secret?.path || '/',
  })

  const highlightContent =
    isRevealed && value.includes('${') ? <SecretReferenceHighlight value={value} /> : undefined

  // Share and override label the value with the row's (possibly renamed) key
  const labelledSecret = useMemo(
    () => (secret ? ({ ...secret, key: rowKey } as SecretType) : null),
    [secret, rowKey]
  )

  // History offers "restore this value" — the only property it writes back
  const handleHistoryRestore = useCallback(
    (_id: string, property: string, restored: string) => {
      if (property === 'value') handleValueChange(restored)
    },
    [handleValueChange]
  )

  const trayRef = useRef<HTMLDivElement>(null)
  // The menu hangs from the cell's right edge. Where the column is narrower than it, or scrolled part-way
  // under the key column, its first buttons would be under that column: it moves right, as far as the grid shows
  const placeTray = useCallback(() => {
    const cell = rootRef.current
    const tray = trayRef.current
    const keyCell = cell?.closest('tr')?.cells[0]
    const scroller = cell?.closest('table')?.parentElement
    if (!cell || !tray || !keyCell || !scroller) return
    const cellRight = cell.getBoundingClientRect().right
    const covered = keyCell.getBoundingClientRect().right - (cellRight - tray.offsetWidth)
    const room = scroller.getBoundingClientRect().left + scroller.clientWidth - cellRight
    const shift = Math.max(0, Math.min(covered, room))
    tray.style.right = shift > 0 ? `${-shift}px` : ''
  }, [])
  // The first hover mounts the menu, so it is placed once it is there
  useLayoutEffect(() => {
    if (trayMounted) placeTray()
  }, [trayMounted, placeTray])
  useEffect(() => {
    if (highlighted)
      rootRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' })
  }, [highlighted])

  const status: SecretCellStatus =
    secret === null ? 'missing' : value === '' && !isSealedAndSaved ? 'blank' : 'present'

  const cellTint = highlighted
    ? STATUS_FLASH_STYLES[status]
    : stagedForDelete
      ? 'bg-red-400/20 dark:bg-red-400/10'
      : isNew
        ? 'bg-emerald-400/10'
        : valueModified
          ? 'bg-amber-400/20 dark:bg-amber-400/10'
          : status === 'missing' || status === 'blank'
            ? STATUS_CELL_STYLES[status]
            : ''

  const textColor = stagedForDelete
    ? 'text-red-700 dark:text-red-400 line-through'
    : isNew
      ? 'text-emerald-700 dark:text-emerald-200'
      : valueModified
        ? 'text-amber-700 dark:text-amber-300'
        : 'text-zinc-900 dark:text-zinc-100'

  if (secret === null) {
    return (
      <div ref={rootRef} className="h-full">
        {groupSetUp && !keyIsStagedForDelete ? (
          <SetUpCell setUp={groupSetUp} envId={env.id} envName={env.name} />
        ) : (
          <MissingCell
            actionLabel={inRotatingGroup ? 'Add static value' : 'Add value'}
            onAction={() => {
              focusValueRef.current = true
              addValue(rowId, env)
              setIsRevealed(true)
            }}
            disabled={keyIsStagedForDelete}
            title={`${rowKey || 'This key'} is missing in ${env.name}`}
            className={clsx(
              // The title names the key
              'ph-no-capture transition-colors duration-300',
              highlighted && STATUS_FLASH_STYLES.missing
            )}
          />
        )}
      </div>
    )
  }

  const showTypeToggle = !stagedForDelete && userCanUpdate && !isSealedAndSaved
  const canReveal = !isBoolean && !isSealedAndSaved
  const canCopy = !isSealedAndSaved
  const hasHistory = Boolean(serverSecret) && !stagedForDelete
  const hasOverride = Boolean(serverSecret) && !stagedForDelete && !isSealedAndSaved
  const canShare = Boolean(serverSecret) && !isSealedAndSaved && Boolean(labelledSecret)

  // Copying a value that is still masked reads it all the same
  const logMaskedCopy = () => {
    if (!isRevealed && serverSecret) logReads([serverSecret.id])
  }
  const copyValue = () =>
    navigator.clipboard.writeText(value).then(() => {
      toast.info('Copied', { autoClose: 1500 })
      logMaskedCopy()
    })

  const revealButton = (
    <Button
      variant="menu"
      size="sm"
      tabIndex={-1}
      onClick={toggleReveal}
      title={isRevealed ? 'Mask value' : 'Reveal value'}
    >
      <span className="flex h-5 items-center">{isRevealed ? <FaEyeSlash /> : <FaEye />}</span>
    </Button>
  )
  const copyButton = (labelled: boolean) => (
    <CopyButton
      value={value}
      buttonVariant="menu"
      size="sm"
      onCopy={logMaskedCopy}
      // Mostly an icon alone, too small for "Copied!"
      feedback="color"
    >
      <div className="flex h-5 items-center gap-1">
        <FaCopy className="size-3" />
        {labelled && <span className="hidden xl:inline">Copy</span>}
      </div>
    </CopyButton>
  )

  // The value's actions, as the hover menu (tray) and the bar under the field (focus) show them
  const actionButtons = (
    <>
      {/* Saved sealed values keep their type: they show "Sealed" instead */}
      {showTypeToggle && (
        <TypeSelector
          currentType={secret.type ?? ApiSecretTypeChoices.Secret}
          onChange={(type) => updateType(rowId, env.id, type)}
          condensed
        />
      )}

      {isMultiLine && (
        <Button
          variant="menu"
          size="sm"
          tabIndex={-1}
          onClick={() => setExpanded((current) => !current)}
          title={expanded ? 'Collapse' : 'Expand'}
        >
          <span className="flex h-5 items-center">
            {expanded ? <FaCompressArrowsAlt /> : <FaExpandArrowsAlt />}
          </span>
        </Button>
      )}

      {canReveal && revealButton}
      {isSealedAndSaved && (
        <span
          className="flex items-center gap-1 px-2 py-0.5 text-2xs text-neutral-500"
          title="This secret is sealed and cannot be revealed"
        >
          <FaLock /> Sealed
        </span>
      )}

      {hasHistory && (
        <HistoryDialog
          secret={secret}
          handlePropertyChange={handleHistoryRestore}
          labelFrom="xl"
          size="sm"
        />
      )}

      {hasOverride && (
        <OverrideDialog
          secretId={serverSecret!.id}
          secretName={rowKey}
          environment={env}
          override={secret.override ?? null}
          labelFrom="xl"
          size="sm"
        />
      )}

      {canCopy && copyButton(true)}

      {canShare && (
        <ShareSecretDialog
          secret={labelledSecret!}
          userCanCreateLockbox={canCreateLockbox}
          size="sm"
        />
      )}

      {userCanDelete && (
        <Button
          variant="danger"
          size="sm"
          tabIndex={-1}
          onClick={() => deleteValue(rowId, env)}
          title={
            secret.stagedForDelete ? 'Restore this value' : `Delete this value from ${env.name}`
          }
        >
          <span className="flex h-5 items-center">
            {secret.stagedForDelete ? <FaUndo /> : <FaTrashAlt />}
          </span>
        </Button>
      )}
    </>
  )

  return (
    <div
      ref={rootRef}
      // Raised while active so its menu rises over the sticky header (z-20) and the row above,
      // yet stays under the sticky key column (z-30) when scrolled beneath it
      className={clsx(
        'group/cell relative h-full transition-colors hover:z-[25] focus-within:z-[25] focus:outline-none',
        tintFade(cellTint !== ''),
        cellTint
      )}
      // A click on a field that can't be edited (sealed, read-only) still selects the cell
      tabIndex={actionsMode === 'focus' ? -1 : undefined}
      {...(actionsMode === 'inline' ? contextMenu : {})}
      onMouseEnter={() => {
        setTrayMounted(true)
        placeTray()
        if (revealOnHover && !isRevealed) revealValue()
      }}
      onFocus={() => {
        setTrayMounted(true)
        placeTray()
        select()
      }}
    >
      <div
        className={clsx(
          'relative flex h-full items-start gap-1 px-1 py-0.5 transition-colors',
          FIELD_FILL,
          actionsMode === 'focus' && 'flex-wrap',
          // Still lit while one of its dialogs has the focus
          selected && 'bg-zinc-200 ring-1 dark:bg-zinc-700'
        )}
      >
        {isBoolean && !stagedForDelete && (
          <div className="flex h-8 items-center px-1">
            <Switch
              title="Toggle value"
              checked={value.toLowerCase() === 'true'}
              onChange={() => handleValueChange(toggleBooleanKeepingCase(value))}
              disabled={!userCanUpdate}
              className={clsx(
                value.toLowerCase() === 'true'
                  ? 'bg-emerald-400/10 ring-emerald-400/20'
                  : 'bg-neutral-500/40 ring-neutral-500/30',
                'relative inline-flex h-6 w-11 items-center rounded-full ring-1 ring-inset'
              )}
            >
              <span className="sr-only">Toggle</span>
              <span
                className={clsx(
                  value.toLowerCase() === 'true'
                    ? 'translate-x-6 bg-emerald-400'
                    : 'translate-x-1 bg-neutral-500',
                  'flex h-4 w-4 transform items-center justify-center rounded-full transition'
                )}
              />
            </Switch>
          </div>
        )}

        <div
          className={clsx(
            'relative min-w-0 flex-1',
            // While editing, the text stops short of the buttons over its end, so the caret and
            // every character stay in view (a long line scrolls)
            actionsMode === 'inline' && 'group-focus-within/cell:pr-[var(--rail,0px)]'
          )}
        >
          <MaskedTextarea
            ref={textareaRef}
            className={clsx(INPUT_BASE_STYLE, tintFade(stagedForDelete || isNew || valueModified), textColor)}
            value={isSealedAndSaved ? '' : value}
            onChange={(next) => {
              handleValueChange(next)
              autocomplete.handleChange()
            }}
            onKeyDown={(e) => {
              // Autocomplete claims Tab to accept a suggestion
              autocomplete.handleKeyDown(e)
              if (e.key === 'Tab' && !e.shiftKey && !e.defaultPrevented) {
                if (focusNextGridField(e.currentTarget)) e.preventDefault()
              }
            }}
            onSelect={autocomplete.handleSelect}
            onBlur={() => {
              autocomplete.handleBlur()
              // Back to the value's start once editing ends, as the cell reads at rest
              if (actionsMode === 'inline' && textareaRef.current)
                textareaRef.current.scrollLeft = 0
            }}
            onFocus={() => {
              setExpanded(true)
              autocomplete.handleFocus()
              // A new value that starts prefilled (a reference's `${`) is typed on from its end
              if (isNew && value) textareaRef.current?.setSelectionRange(value.length, value.length)
            }}
            isRevealed={isRevealed}
            expanded={expanded}
            readOnly={isRotating}
            disabled={stagedForDelete || isSealedAndSaved || (!userCanUpdate && !isRotating)}
            placeholder={isSealedAndSaved ? 'Sealed secret' : undefined}
            highlightContent={highlightContent}
          />
          <ReferenceAutocompleteDropdown
            suggestions={autocomplete.suggestions}
            activeIndex={autocomplete.activeIndex}
            onSelect={autocomplete.acceptSuggestion}
            onNavigate={autocomplete.navigateToSuggestion}
            visible={autocomplete.isOpen}
          />
        </div>

        {sameAsProd && value !== '' && (
          <FaCheckCircle
            className="mt-2 shrink-0 text-2xs"
            style={{ color: envColor(sameAsProd) }}
            title={`This value is the same as ${sameAsProd.name}`}
          />
        )}

        {/* Rises above the value on hover; icons sit in a text line's height, so every button matches */}
        {actionsMode === 'tray' && trayMounted && (
          <div
            ref={trayRef}
            className={clsx(
              'absolute bottom-full right-0 flex items-center gap-1',
              GRID_TRAY,
              // Hidden, it sits over the value — it must not take clicks meant for the field
              'pointer-events-none translate-y-full opacity-0 transition ease group-focus-within/cell:pointer-events-auto group-focus-within/cell:translate-y-0 group-focus-within/cell:opacity-100 group-hover/cell:pointer-events-auto group-hover/cell:translate-y-0 group-hover/cell:opacity-100'
            )}
          >
            {actionButtons}
          </div>
        )}

        {/* Under the field once it's clicked, in the cell's flow, so it covers nothing. Pressing a
            button keeps the focus in the field, as typing goes on there */}
        {actionsMode === 'focus' && trayMounted && (
          <div
            className={clsx(
              'basis-full flex-wrap items-center gap-1 pb-0.5 font-sans',
              selected ? 'flex' : 'hidden'
            )}
            onMouseDown={(e) => {
              if (e.currentTarget.contains(e.target as Node)) e.preventDefault()
            }}
          >
            {actionButtons}
          </div>
        )}

        {/* Inside the cell, over the end of the value's first line; the rest in its menu. As wide
            as the cell, it measures it: a narrow cell keeps only ⋯ (reveal and copy are in the menu) */}
        {actionsMode === 'inline' && trayMounted && (
          <div className="pointer-events-none absolute inset-x-1 top-1.5 flex justify-end font-sans [container-type:inline-size]">
            <div
              ref={railRef}
              className={clsx(
                'flex items-center gap-px pl-3 [&_button]:px-1.5',
                'bg-gradient-to-r from-transparent to-zinc-200 to-[0.75rem] dark:to-zinc-700',
                // Only the buttons take clicks: the faded edge passes them to the field under it
                menu.place
                  ? 'opacity-100 [&_button]:pointer-events-auto'
                  : 'opacity-0 transition-opacity group-focus-within/cell:opacity-100 group-hover/cell:opacity-100 group-focus-within/cell:[&_button]:pointer-events-auto group-hover/cell:[&_button]:pointer-events-auto'
              )}
            >
              <span className="hidden items-center gap-px [@container_(min-width:10rem)]:flex">
                {canReveal && revealButton}
                {canCopy && copyButton(false)}
              </span>
              <Button
                ref={moreRef}
                variant="menu"
                size="sm"
                tabIndex={-1}
                title="More actions · or right-click the value"
                aria-haspopup="menu"
                aria-expanded={Boolean(menu.place)}
                onClick={() => (menu.place ? menu.close() : menu.openFrom(moreRef.current!))}
              >
                <span className="flex h-5 items-center">
                  <FaEllipsisH />
                </span>
              </Button>
            </div>
          </div>
        )}
        {actionsMode === 'inline' && (
          <CellMenu menu={menu} label={`${rowKey || 'Value'} in ${env.name}`} anchorRef={moreRef}>
            {canReveal && (
              <CellMenuItem
                icon={isRevealed ? FaEyeSlash : FaEye}
                label={isRevealed ? 'Mask value' : 'Reveal value'}
                onClick={toggleReveal}
              />
            )}
            {canCopy && <CellMenuItem icon={FaCopy} label="Copy value" onClick={copyValue} />}
            {isMultiLine && (
              <CellMenuItem
                icon={expanded ? FaCompressArrowsAlt : FaExpandArrowsAlt}
                label={expanded ? 'Collapse' : 'Expand'}
                onClick={() => setExpanded((current) => !current)}
              />
            )}
            {showTypeToggle && (
              <>
                <CellMenuDivider />
                <div className="px-1 py-0.5">
                  <TypeSelector
                    currentType={secret.type ?? ApiSecretTypeChoices.Secret}
                    onChange={(type) => updateType(rowId, env.id, type)}
                    condensed
                    labelled
                  />
                </div>
              </>
            )}
            {(hasHistory || hasOverride || canShare) && <CellMenuDivider />}
            {hasHistory && (
              <HistoryDialog
                secret={secret}
                handlePropertyChange={handleHistoryRestore}
                labelFrom="always"
                size="sm"
              />
            )}
            {hasOverride && (
              <OverrideDialog
                secretId={serverSecret!.id}
                secretName={rowKey}
                environment={env}
                override={secret.override ?? null}
                labelFrom="always"
                size="sm"
              />
            )}
            {canShare && (
              <ShareSecretDialog
                secret={labelledSecret!}
                userCanCreateLockbox={canCreateLockbox}
                labelFrom="always"
                size="sm"
              />
            )}
            {userCanDelete && (
              <>
                <CellMenuDivider />
                <CellMenuItem
                  icon={secret.stagedForDelete ? FaUndo : FaTrashAlt}
                  label={secret.stagedForDelete ? 'Restore value' : `Delete from ${env.name}`}
                  onClick={() => deleteValue(rowId, env)}
                  danger
                />
              </>
            )}
          </CellMenu>
        )}
      </div>
    </div>
  )
}

const cellSecretEqual = (a: SecretWithFlags | null | undefined, b: SecretWithFlags | null | undefined) => {
  if (!a || !b) return !a && !b
  return (
    a.id === b.id &&
    a.value === b.value &&
    a.type === b.type &&
    a.rotatingSecretId === b.rotatingSecretId &&
    (a.stagedForDelete ?? false) === (b.stagedForDelete ?? false) &&
    (a.override?.value ?? null) === (b.override?.value ?? null) &&
    (a.override?.isActive ?? null) === (b.override?.isActive ?? null)
  )
}

const areEnvValueCellsEqual = (prev: EnvValueCellProps, next: EnvValueCellProps) =>
  prev.rowId === next.rowId &&
  prev.rowKey === next.rowKey &&
  prev.entry.env.id === next.entry.env.id &&
  prev.entry.env.name === next.entry.env.name &&
  prev.keyIsStagedForDelete === next.keyIsStagedForDelete &&
  prev.sameAsProd === next.sameAsProd &&
  prev.inRotatingGroup === next.inRotatingGroup &&
  prev.envRevealed === next.envRevealed &&
  prev.revealOnHover === next.revealOnHover &&
  prev.highlighted === next.highlighted &&
  prev.actionsMode === next.actionsMode &&
  prev.canUpdateSecrets === next.canUpdateSecrets &&
  prev.canDeleteSecrets === next.canDeleteSecrets &&
  prev.canCreateLockbox === next.canCreateLockbox &&
  prev.updateValue === next.updateValue &&
  prev.updateType === next.updateType &&
  prev.addValue === next.addValue &&
  prev.deleteValue === next.deleteValue &&
  prev.logReads === next.logReads &&
  cellSecretEqual(prev.entry.secret, next.entry.secret) &&
  // Server fields drive isSealedAndSaved and the modified tint; a deploy only changes them
  cellSecretEqual(prev.serverEntry?.secret, next.serverEntry?.secret)

export const EnvValueCell = memo(EnvValueCellBase, areEnvValueCellsEqual)
