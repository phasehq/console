'use client'

import { MouseEvent, useLayoutEffect, useRef, useState } from 'react'
import clsx from 'clsx'
import { Popover, PopoverButton, PopoverPanel } from '@headlessui/react'
import { FaChevronDown } from 'react-icons/fa'
import { FaPlus } from 'react-icons/fa6'
import { EnvironmentType } from '@/apollo/graphql'
import { MENU_SURFACE } from '@/components/common/menuStyles'
import { envColor } from '@/utils/environment'

/** Shift, Cmd or Ctrl add an env to those shown, or take it away, instead of showing it alone */
const additive = (e: MouseEvent) => e.shiftKey || e.metaKey || e.ctrlKey

type TabActions = {
  /** Shows only this env */
  onShowOnly: (envId: string) => void
  /** Shows it alongside the envs shown, or hides it */
  onToggle: (envId: string) => void
}

/** An env that isn't shown: its name switches to it, its dot (a + on hover) shows it alongside */
export const InactiveEnvTab = ({
  env,
  onShowOnly,
  onToggle,
  className,
}: TabActions & { env: EnvironmentType; className?: string }) => (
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
      {env.name}
    </button>
  </div>
)

/** The env on show, as the open tab of the header's strip: joined to the grid below it */
export const ActiveEnvTab = ({ env }: { env: EnvironmentType }) => (
  <span
    aria-current="true"
    className="relative z-10 -mb-px flex shrink-0 items-center self-stretch border-x border-neutral-500/20 bg-zinc-100 px-3 text-xs font-semibold text-zinc-900 first:border-l-0 dark:bg-zinc-800 dark:text-zinc-100"
  >
    {/* The env's color along the top. Not an inset shadow: Firefox bleeds those at the other
        edges when the tab sits at a fractional position */}
    <span
      aria-hidden
      className="absolute inset-x-0 top-0 h-0.5"
      style={{ backgroundColor: envColor(env) }}
    />
    {env.name}
  </span>
)

/** Closed tabs that don't fit, folded into one: a list to switch to or add from */
export const MoreEnvTabs = ({
  environments,
  onShowOnly,
  onToggle,
}: TabActions & { environments: EnvironmentType[] }) => (
  <Popover className="shrink-0">
    <PopoverButton
      title={`${environments.length} more environment${environments.length === 1 ? '' : 's'}`}
      className="flex h-7 items-center gap-1 whitespace-nowrap rounded-md px-2 text-xs text-neutral-500 transition-colors hover:bg-zinc-300/60 hover:text-zinc-900 focus:outline-none data-[open]:bg-zinc-300/60 data-[open]:text-zinc-900 dark:hover:bg-zinc-700/60 dark:hover:text-zinc-100 dark:data-[open]:bg-zinc-700/60 dark:data-[open]:text-zinc-100"
    >
      +{environments.length} more
      <FaChevronDown className="text-[8px]" />
    </PopoverButton>
    <PopoverPanel
      anchor={{ to: 'bottom end', gap: 4 }}
      className={clsx(
        'z-50 flex w-48 flex-col gap-0.5 rounded-md p-1.5 focus:outline-none',
        MENU_SURFACE
      )}
    >
      {({ close }) => (
        <>
          <span className="px-2 pb-1 pt-0.5 text-3xs font-medium uppercase tracking-wide text-neutral-500">
            Hidden
          </span>
          {environments.map((env) => (
            <InactiveEnvTab
              key={env.id}
              env={env}
              onShowOnly={(envId) => {
                close()
                onShowOnly(envId)
              }}
              onToggle={(envId) => {
                close()
                onToggle(envId)
              }}
              className="w-full"
            />
          ))}
        </>
      )}
    </PopoverPanel>
  </Popover>
)

// Room kept for "+N more" when tabs don't fit, and the gap between tabs, in px
const MORE_PX = 84
const GAP_PX = 0

/**
 * Every env as a tab, in column order, the one on show open. Those that don't fit fold into
 * "+N more", the open one always kept in view.
 */
export const EnvTabStrip = ({
  environments,
  activeId,
  onShowOnly,
  onToggle,
}: TabActions & { environments: EnvironmentType[]; activeId: string }) => {
  const rowRef = useRef<HTMLDivElement>(null)
  const measureRef = useRef<HTMLDivElement>(null)
  const [folded, setFolded] = useState<string[]>([])

  useLayoutEffect(() => {
    const row = rowRef.current
    const ruler = measureRef.current
    if (!row || !ruler) return
    const measure = () => {
      const widths = Array.from(ruler.children).map((tab) => (tab as HTMLElement).offsetWidth)
      const room = row.clientWidth
      const total = widths.reduce((sum, width) => sum + width + GAP_PX, 0)
      let next: string[] = []
      if (total > room) {
        // In order while they fit beside "+N more"; then the open one, in place of the last that did
        const shown: number[] = []
        let used = 0
        environments.forEach((_, i) => {
          if (used + widths[i] + GAP_PX <= room - MORE_PX && shown.length === i) {
            shown.push(i)
            used += widths[i] + GAP_PX
          }
        })
        const active = environments.findIndex((env) => env.id === activeId)
        if (active !== -1 && !shown.includes(active)) {
          while (shown.length > 0 && used + widths[active] + GAP_PX > room - MORE_PX)
            used -= widths[shown.pop()!] + GAP_PX
          shown.push(active)
        }
        next = environments.filter((_, i) => !shown.includes(i)).map((env) => env.id)
      }
      setFolded((prev) => (prev.join() === next.join() ? prev : next))
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(row)
    return () => observer.disconnect()
  }, [environments, activeId])

  const tab = (env: EnvironmentType) =>
    env.id === activeId ? (
      <ActiveEnvTab key={env.id} env={env} />
    ) : (
      <InactiveEnvTab key={env.id} env={env} onShowOnly={onShowOnly} onToggle={onToggle} />
    )

  return (
    <div ref={rowRef} className="relative flex h-9 min-w-0 flex-1 items-center">
      {environments.filter((env) => !folded.includes(env.id)).map(tab)}
      {folded.length > 0 && (
        <MoreEnvTabs
          environments={environments.filter((env) => folded.includes(env.id))}
          onShowOnly={onShowOnly}
          onToggle={onToggle}
        />
      )}
      {/* Every tab at its own width, out of sight, to work out which fit */}
      <div
        ref={measureRef}
        aria-hidden
        inert
        className="pointer-events-none invisible absolute left-0 top-0 flex h-9 items-center"
      >
        {environments.map(tab)}
      </div>
    </div>
  )
}
