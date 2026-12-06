'use client'

import { KeyboardEvent, MouseEvent, ReactNode, useEffect, useRef } from 'react'
import clsx from 'clsx'
import { FaPlus } from 'react-icons/fa6'
import { TbColumns } from 'react-icons/tb'
import { EnvironmentType } from '@/apollo/graphql'
import { envColor } from '@/utils/environment'
import { UndeployedMark } from './EnvTabs'

/** Shift, Cmd or Ctrl add a tab to those shown, or take it away, as grouping sheets does */
const additive = (e: MouseEvent) => e.shiftKey || e.metaKey || e.ctrlKey

/** One sheet tab: tall enough to hit easily, joined to the grid above while it's open */
const SheetTab = ({
  active,
  accent,
  title,
  onClick,
  children,
}: {
  active: boolean
  /** The open tab's underline */
  accent: string
  title?: string
  onClick: (e: MouseEvent) => void
  children: ReactNode
}) => (
  <button
    type="button"
    role="tab"
    aria-selected={active}
    tabIndex={active ? 0 : -1}
    title={title}
    onClick={onClick}
    className={clsx(
      'relative flex h-full min-w-[7.5rem] shrink-0 items-center justify-center gap-2 whitespace-nowrap border-r border-neutral-500/20 px-4 text-xs transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500',
      active
        ? // The open sheet: the rows' colour, and over the bar's top border, so it reads as one with the grid
          '-mt-px bg-zinc-100 font-semibold text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100'
        : 'text-neutral-500 hover:bg-zinc-300/60 hover:text-zinc-900 dark:hover:bg-zinc-700/60 dark:hover:text-zinc-100'
    )}
  >
    {children}
    {active && (
      <span
        aria-hidden
        className="absolute inset-x-0 bottom-0 h-[3px]"
        style={{ backgroundColor: accent }}
      />
    )}
  </button>
)

/**
 * Environments as sheet tabs along the grid's foot, as a spreadsheet has them. All environments
 * comes first and shows every column, to scroll across; an environment's tab shows it alone.
 * Shift, Cmd or Ctrl-click groups tabs, to show a few side by side.
 */
export const EnvSheetTabs = ({
  environments,
  shownEnvIds,
  dirtyEnvIds,
  onShowAll,
  onShowOnly,
  onToggle,
  onNewEnvironment,
}: {
  environments: EnvironmentType[]
  /** The envs the grid shows */
  shownEnvIds: string[]
  /** Envs holding undeployed changes */
  dirtyEnvIds?: ReadonlySet<string>
  onShowAll: () => void
  /** Shows only this env */
  onShowOnly: (envId: string) => void
  /** Shows it alongside the envs shown, or hides it */
  onToggle: (envId: string) => void
  onNewEnvironment?: () => void
}) => {
  const allShown = environments.every((env) => shownEnvIds.includes(env.id))
  const stripRef = useRef<HTMLDivElement>(null)

  // The open tab stays in view as the strip scrolls
  const openKey = allShown ? 'all' : shownEnvIds.join(',')
  useEffect(() => {
    stripRef.current
      ?.querySelector<HTMLElement>('[aria-selected="true"]')
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [openKey])

  // Left and right move between tabs, as in any tab list
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    const tabs = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]'))
    const at = tabs.indexOf(document.activeElement as HTMLElement)
    if (at === -1) return
    e.preventDefault()
    const next = tabs[(at + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length]
    next.focus()
    next.click()
  }

  const dirtyNames = environments.filter((env) => dirtyEnvIds?.has(env.id)).map((env) => env.name)

  return (
    <div className="flex h-11 shrink-0 items-stretch border-t border-neutral-500/20 bg-zinc-200 dark:bg-zinc-900">
      <div
        ref={stripRef}
        role="tablist"
        aria-label="Environments"
        onKeyDown={onKeyDown}
        className="flex min-w-0 items-stretch overflow-x-auto [scrollbar-width:none]"
      >
        <SheetTab
          active={allShown}
          accent="#10b981"
          title="Show every environment"
          onClick={onShowAll}
        >
          <TbColumns aria-hidden className="shrink-0 text-sm" />
          <span className="flex">
            All environments
            {/* Changes anywhere, as the tab that holds them all */}
            {dirtyNames.length > 0 && <UndeployedMark envNames={dirtyNames} />}
          </span>
        </SheetTab>
        {environments.map((env) => {
          const active = !allShown && shownEnvIds.includes(env.id)
          return (
            <SheetTab
              key={env.id}
              active={active}
              accent={envColor(env)}
              title={`Show ${env.name} · Shift-click to show it alongside`}
              onClick={(e) => {
                if (additive(e)) onToggle(env.id)
                // Already the one on show: nothing to switch to
                else if (!(shownEnvIds.length === 1 && shownEnvIds[0] === env.id))
                  onShowOnly(env.id)
              }}
            >
              <span
                aria-hidden
                className="h-2 w-2 shrink-0 rounded-full"
                style={{ backgroundColor: envColor(env) }}
              />
              <span className="flex">
                {env.name}
                {dirtyEnvIds?.has(env.id) && <UndeployedMark envNames={[env.name]} />}
              </span>
            </SheetTab>
          )
        })}
      </div>
      {onNewEnvironment && (
        <button
          type="button"
          onClick={onNewEnvironment}
          title="New environment"
          aria-label="New environment"
          className="flex w-11 shrink-0 items-center justify-center text-neutral-500 transition-colors hover:bg-zinc-300/60 hover:text-zinc-900 dark:hover:bg-zinc-700/60 dark:hover:text-zinc-100"
        >
          <FaPlus className="text-xs" />
        </button>
      )}
    </div>
  )
}
