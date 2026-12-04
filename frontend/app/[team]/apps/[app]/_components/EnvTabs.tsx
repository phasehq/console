'use client'

import { MouseEvent, ReactNode, useLayoutEffect, useRef, useState } from 'react'
import clsx from 'clsx'
import { Popover, PopoverButton, PopoverPanel } from '@headlessui/react'
import { FaChevronDown } from 'react-icons/fa'
import { FaPlus } from 'react-icons/fa6'
import { TbColumns } from 'react-icons/tb'
import { EnvironmentType } from '@/apollo/graphql'
import { MENU_LIT_ON_HOVER, MENU_SURFACE } from '@/components/common/menuStyles'
import { envColor } from '@/utils/environment'

/** Shift, Cmd or Ctrl add an env to those shown, or take it away, instead of showing it alone */
const additive = (e: MouseEvent) => e.shiftKey || e.metaKey || e.ctrlKey

type TabActions = {
  /** Shows only this env */
  onShowOnly: (envId: string) => void
  /** Shows it alongside the envs shown, or hides it */
  onToggle: (envId: string) => void
}

/**
 * Undeployed changes in the envs named, shown or not, which the next deploy takes: an asterisk
 * after the name, as an editor marks a file with unsaved changes
 */
export const UndeployedMark = ({ envNames }: { envNames: string[] }) => {
  const label = `${envNames.join(', ')} ${envNames.length === 1 ? 'has' : 'have'} undeployed changes`
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className="shrink-0 pl-px font-semibold text-amber-600 dark:text-amber-400"
    >
      *
    </span>
  )
}

/** A name that keeps its undeployed mark in view however it truncates */
export const NameWithMark = ({
  name,
  dirty,
  className,
}: {
  name: string
  dirty?: boolean
  className?: string
}) => (
  <span className={clsx('flex min-w-0', className)}>
    <span className="truncate">{name}</span>
    {dirty && <UndeployedMark envNames={[name]} />}
  </span>
)

/** An env that isn't shown: its name switches to it, its dot (a + on hover) shows it alongside */
export const InactiveEnvTab = ({
  env,
  onShowOnly,
  onToggle,
  dirty,
  className,
}: TabActions & { env: EnvironmentType; dirty?: boolean; className?: string }) => (
  <div
    className={clsx(
      'group/tab flex h-7 shrink-0 items-center rounded-md transition-colors hover:bg-zinc-300/60 dark:hover:bg-zinc-700/60',
      className
    )}
  >
    <button
      type="button"
      onClick={() => onToggle(env.id)}
      title={`Show ${env.name} alongside`}
      aria-label={`Show ${env.name} alongside`}
      className="ml-0.5 flex h-5 w-4 shrink-0 items-center justify-center rounded text-neutral-500 hover:bg-zinc-400/40 hover:text-zinc-900 dark:hover:bg-zinc-600 dark:hover:text-zinc-100"
    >
      <span
        className="h-1.5 w-1.5 rounded-full group-focus-within/tab:hidden group-hover/tab:hidden"
        style={{ backgroundColor: envColor(env) }}
      />
      <FaPlus className="hidden text-[9px] group-focus-within/tab:block group-hover/tab:block" />
    </button>
    <button
      type="button"
      onClick={(e) => (additive(e) ? onToggle(env.id) : onShowOnly(env.id))}
      title={`Show ${env.name} · Shift-click to show it alongside`}
      className="flex h-full items-center whitespace-nowrap pl-0.5 pr-2 text-xs text-neutral-500 transition-colors group-hover/tab:text-zinc-900 dark:group-hover/tab:text-zinc-100"
    >
      <NameWithMark name={env.name} dirty={dirty} />
    </button>
  </div>
)

/**
 * The env on show, as the open tab: the header's colour, as its column header has, with its
 * tools beside its name. Its name goes back to the envs shown before.
 */
export const ActiveEnvTab = ({
  env,
  restoreTitle,
  onRestore,
  children,
}: {
  env: EnvironmentType
  /** What a click on its name does: shows every env, or those shown before */
  restoreTitle: string
  onRestore: () => void
  /** Its tools: syncs, reveal, settings and its menu */
  children?: ReactNode
}) => (
  <div className="relative flex shrink-0 items-center gap-0.5 self-stretch border-x border-neutral-500/20 pl-1 pr-0.5">
    {/* The env's color along the top. Not an inset shadow: Firefox bleeds those at the other
        edges when the tab sits at a fractional position */}
    <span
      aria-hidden
      className="absolute inset-x-0 top-0 h-0.5"
      style={{ backgroundColor: envColor(env) }}
    />
    <button
      type="button"
      aria-current="true"
      onClick={onRestore}
      title={restoreTitle}
      className="group/open flex items-center gap-1.5 whitespace-nowrap rounded px-2 py-0.5 text-xs font-semibold text-zinc-900 transition-colors hover:bg-zinc-300/60 dark:text-zinc-100 dark:hover:bg-zinc-700/60"
    >
      {env.name}
      <TbColumns
        aria-hidden
        className="shrink-0 text-xs text-neutral-500 opacity-0 transition-opacity group-hover/open:opacity-100 group-focus-visible/open:opacity-100"
      />
    </button>
    {children}
  </div>
)

/** Hidden envs that don't fit as tabs, folded into one: a list to show them alongside from */
export const MoreEnvTabs = ({
  environments,
  onToggle,
  onShowAll,
  dirtyEnvIds,
}: {
  environments: EnvironmentType[]
  /** Shows it alongside the envs shown */
  onToggle: (envId: string) => void
  onShowAll: () => void
  /** Envs holding undeployed changes */
  dirtyEnvIds?: ReadonlySet<string>
}) => (
  <Popover className="shrink-0">
    <PopoverButton
      title={`${environments.length} more environment${environments.length === 1 ? '' : 's'}`}
      className="flex h-7 items-center gap-1 whitespace-nowrap rounded-md px-2 text-xs text-neutral-500 transition-colors hover:bg-zinc-300/60 hover:text-zinc-900 focus:outline-none data-[open]:bg-zinc-300/60 data-[open]:text-zinc-900 dark:hover:bg-zinc-700/60 dark:hover:text-zinc-100 dark:data-[open]:bg-zinc-700/60 dark:data-[open]:text-zinc-100"
    >
      <span className="flex">
        +{environments.length} more
        {/* Changes in a folded env still show */}
        {environments.some((env) => dirtyEnvIds?.has(env.id)) && (
          <UndeployedMark
            envNames={environments.filter((env) => dirtyEnvIds?.has(env.id)).map((env) => env.name)}
          />
        )}
      </span>
      <FaChevronDown className="text-[8px]" />
    </PopoverButton>
    <PopoverPanel
      anchor={{ to: 'bottom end', gap: 4 }}
      className={clsx(
        'z-50 flex w-52 flex-col gap-px rounded-md p-1.5 focus:outline-none',
        MENU_SURFACE
      )}
    >
      {({ close }) => (
        <>
          <span className="px-2 pb-1 pt-0.5 text-3xs font-medium uppercase tracking-wide text-neutral-500">
            Show alongside
          </span>
          {environments.map((env) => (
            <button
              key={env.id}
              type="button"
              onClick={() => {
                close()
                onToggle(env.id)
              }}
              title={`Show ${env.name} alongside`}
              className={clsx(
                'group/item flex h-7 w-full items-center gap-2 rounded-md px-2 text-left text-xs transition-colors focus:outline-none',
                MENU_LIT_ON_HOVER,
                'data-[focus]:bg-zinc-100 dark:data-[focus]:bg-zinc-700'
              )}
            >
              <span
                aria-hidden
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ backgroundColor: envColor(env) }}
              />
              <NameWithMark name={env.name} dirty={dirtyEnvIds?.has(env.id)} className="flex-1" />
              <FaPlus
                aria-hidden
                className="shrink-0 text-[9px] text-neutral-500 opacity-0 transition-opacity group-hover/item:opacity-100 group-focus-visible/item:opacity-100"
              />
            </button>
          ))}
          <div role="separator" className="mx-1 my-1 border-t border-neutral-500/20" />
          <button
            type="button"
            onClick={() => {
              close()
              onShowAll()
            }}
            className={clsx(
              'flex h-7 w-full items-center gap-2 rounded-md px-2 text-left text-xs text-emerald-700 transition-colors focus:outline-none dark:text-emerald-400',
              MENU_LIT_ON_HOVER
            )}
          >
            <TbColumns aria-hidden className="shrink-0" />
            Show all environments
          </button>
        </>
      )}
    </PopoverPanel>
  </Popover>
)

// Room kept for "+N more" when tabs don't fit, in px
const MORE_PX = 84

/**
 * Every env as a tab, in column order, the one on show open with its tools. Closed tabs that
 * don't fit fold into "+N more"; the open one always shows.
 */
export const EnvTabStrip = ({
  environments,
  activeId,
  restoreTitle,
  onRestore,
  activeTools,
  onShowOnly,
  onToggle,
  onShowAll,
  dirtyEnvIds,
}: TabActions & {
  environments: EnvironmentType[]
  activeId: string
  restoreTitle: string
  onRestore: () => void
  activeTools?: ReactNode
  onShowAll: () => void
  /** Envs holding undeployed changes: a closed tab says so */
  dirtyEnvIds?: ReadonlySet<string>
}) => {
  const rowRef = useRef<HTMLDivElement>(null)
  const activeRef = useRef<HTMLDivElement>(null)
  const measureRef = useRef<HTMLDivElement>(null)
  const [folded, setFolded] = useState<string[]>([])
  const closed = environments.filter((env) => env.id !== activeId)

  useLayoutEffect(() => {
    const row = rowRef.current
    const ruler = measureRef.current
    if (!row || !ruler) return
    const measure = () => {
      // The closed tabs at their own widths, from the copy; the open one from itself
      const widths = new Map(
        Array.from(ruler.children).map((tab) => [
          (tab as HTMLElement).dataset.envId,
          (tab as HTMLElement).offsetWidth,
        ])
      )
      const room = row.clientWidth - (activeRef.current?.offsetWidth ?? 0)
      const others = environments.filter((env) => env.id !== activeId)
      const total = others.reduce((sum, env) => sum + (widths.get(env.id) ?? 0), 0)
      let next: string[] = []
      if (total > room) {
        // In order, while they fit beside "+N more"
        let budget = room - MORE_PX
        const fits = others.findIndex((env) => (budget -= widths.get(env.id) ?? 0) < 0)
        next = others.slice(fits === -1 ? others.length : fits).map((env) => env.id)
      }
      setFolded((prev) => (prev.join() === next.join() ? prev : next))
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    // The open tab's tools can change its width (syncs arrive later)
    const observer = new ResizeObserver(measure)
    observer.observe(row)
    if (activeRef.current) observer.observe(activeRef.current)
    return () => observer.disconnect()
  }, [environments, activeId, dirtyEnvIds])

  return (
    // A phone's column is narrower than the open tab and "+N more" together: there the strip
    // scrolls on its own, rather than make the grid scroll sideways
    <div
      ref={rowRef}
      className="relative flex h-9 min-w-0 flex-1 items-stretch max-md:overflow-x-auto max-md:[scrollbar-width:none]"
    >
      {environments
        .filter((env) => !folded.includes(env.id))
        .map((env) =>
          env.id === activeId ? (
            // First in the strip, its left edge is the key column's
            <div
              key={env.id}
              ref={activeRef}
              className="flex shrink-0 [&:first-child>div]:border-l-0"
            >
              <ActiveEnvTab env={env} restoreTitle={restoreTitle} onRestore={onRestore}>
                {activeTools}
              </ActiveEnvTab>
            </div>
          ) : (
            <div key={env.id} className="flex shrink-0 items-center">
              <InactiveEnvTab
                env={env}
                onShowOnly={onShowOnly}
                onToggle={onToggle}
                dirty={dirtyEnvIds?.has(env.id)}
              />
            </div>
          )
        )}
      {folded.length > 0 && (
        <div className="flex shrink-0 items-center">
          <MoreEnvTabs
            environments={closed.filter((env) => folded.includes(env.id))}
            onToggle={onToggle}
            onShowAll={onShowAll}
            dirtyEnvIds={dirtyEnvIds}
          />
        </div>
      )}
      {/* The closed tabs at their own widths, out of sight, to work out which fit. Clipped, so
          they add nothing to what scrolls */}
      <div
        aria-hidden
        inert
        className="pointer-events-none invisible absolute inset-0 overflow-hidden"
      >
        <div ref={measureRef} className="absolute left-0 top-0 flex h-9 items-center">
          {closed.map((env) => (
            <div key={env.id} data-env-id={env.id} className="flex shrink-0">
              <InactiveEnvTab
                env={env}
                onShowOnly={onShowOnly}
                onToggle={onToggle}
                dirty={dirtyEnvIds?.has(env.id)}
              />
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
