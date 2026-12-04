'use client'

import { Fragment } from 'react'
import { Popover, PopoverButton, PopoverPanel, Transition } from '@headlessui/react'
import clsx from 'clsx'
import { FaChevronDown, FaPlus } from 'react-icons/fa'
import { FaCircle } from 'react-icons/fa6'
import { ApiOrganisationPlanChoices, EnvironmentType } from '@/apollo/graphql'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { MENU_LIT_ON_HOVER, MENU_SURFACE } from '@/components/common/menuStyles'
import { PlanLabel } from '@/components/settings/organisation/PlanLabel'
import { envColor } from '@/utils/environment'
import { NameWithMark } from './EnvTabs'

export const EnvironmentsMenu = ({
  id,
  title,
  environments,
  checkedEnvIds,
  dirtyEnvIds,
  onToggle,
  onSolo,
  onShowAll,
  onNewEnvironment,
  newEnvironmentPlan,
}: {
  id?: string
  title: string
  /** Every env, in column order */
  environments: EnvironmentType[]
  checkedEnvIds: ReadonlySet<string>
  /** Envs holding undeployed changes, which a mark beside their names shows */
  dirtyEnvIds: ReadonlySet<string>
  onToggle: (envId: string) => void
  onSolo: (envId: string) => void
  onShowAll: () => void
  /** Ends the list with New environment; left out for those who can't create one */
  onNewEnvironment?: () => void
  /** Once the plan's env limit is reached: the plan to upgrade to, labelled beside it */
  newEnvironmentPlan?: ApiOrganisationPlanChoices
}) => {
  const checkedCount = environments.filter((env) => checkedEnvIds.has(env.id)).length
  const allShown = checkedCount === environments.length

  return (
    // The negative margin sits on the heading so the button's max-width still fits its text
    <Popover as="h1" id={id} className="relative -ml-1.5 min-w-0">
      <PopoverButton className="group flex max-w-full items-center gap-1.5 rounded-md px-1.5 py-0.5 text-sm font-semibold text-zinc-900 transition-colors hover:bg-zinc-200 focus:outline-none data-[open]:bg-zinc-200 data-[focus]:ring-1 data-[focus]:ring-emerald-500/70 dark:text-zinc-100 dark:hover:bg-zinc-800 dark:data-[open]:bg-zinc-800">
        <span className="truncate">{title}</span>
        <FaChevronDown className="shrink-0 text-[9px] text-neutral-500 transition-transform group-data-[open]:rotate-180" />
      </PopoverButton>
      <Transition
        as={Fragment}
        enter="transition ease-out duration-100"
        enterFrom="opacity-0 scale-95"
        enterTo="opacity-100 scale-100"
        leave="transition ease-in duration-75"
        leaveFrom="opacity-100 scale-100"
        leaveTo="opacity-0 scale-95"
      >
        <PopoverPanel
          anchor={{ to: 'bottom start', gap: 6, padding: 16 }}
          className={clsx(
            'z-50 w-64 rounded-md p-1.5 font-normal focus:outline-none',
            MENU_SURFACE
          )}
        >
          <div className="flex items-center justify-between px-2 pb-1 pt-1.5">
            <span className="text-3xs font-medium uppercase tracking-wide text-neutral-500">
              Environments
            </span>
            <button
              type="button"
              onClick={onShowAll}
              disabled={allShown}
              className="text-2xs text-emerald-600 hover:underline disabled:cursor-default disabled:text-neutral-500 disabled:no-underline dark:text-emerald-400 dark:disabled:text-neutral-500"
            >
              Show all
            </button>
          </div>
          {/* A name shows only that env; its switch shows or hides it beside the others. Each
              lights up on its own, so a row never reads as one target. Taller on a phone, for
              a finger */}
          <ul>
            {environments.map((env) => {
              const checked = checkedEnvIds.has(env.id)
              const isOnlyShown = checked && checkedCount === 1
              const lockReason = isOnlyShown ? 'At least one environment stays shown' : undefined
              return (
                <li
                  key={env.id}
                  className="flex items-center justify-between gap-2 py-px text-xs max-md:min-h-[42px]"
                >
                  <PopoverButton
                    as="button"
                    type="button"
                    onClick={() => {
                      if (!isOnlyShown) onSolo(env.id)
                    }}
                    title={
                      isOnlyShown
                        ? `${env.name} is the only environment shown`
                        : `Show only ${env.name}`
                    }
                    className={clsx(
                      'flex min-w-0 items-center gap-2 rounded-md px-2 py-1 text-left transition-colors focus:outline-none max-md:self-stretch',
                      isOnlyShown
                        ? 'cursor-default'
                        : clsx(
                            MENU_LIT_ON_HOVER,
                            'data-[focus]:bg-zinc-100 dark:data-[focus]:bg-zinc-700'
                          )
                    )}
                  >
                    <FaCircle className="shrink-0 text-[7px]" style={{ color: envColor(env) }} />
                    <NameWithMark
                      name={env.name}
                      dirty={dirtyEnvIds.has(env.id)}
                      className={clsx(!checked && 'text-neutral-500')}
                    />
                  </PopoverButton>
                  {/* A ring of its own on hover; its padding toggles too */}
                  <span
                    title={lockReason ?? `${checked ? 'Hide' : 'Show'} ${env.name}`}
                    onClick={() => {
                      if (!lockReason) onToggle(env.id)
                    }}
                    className={clsx(
                      'mr-0.5 flex shrink-0 rounded-full p-1 transition-colors max-md:p-2',
                      lockReason ? 'cursor-not-allowed' : clsx('cursor-pointer', MENU_LIT_ON_HOVER)
                    )}
                  >
                    <ToggleSwitch
                      size="sm"
                      value={checked}
                      onToggle={() => onToggle(env.id)}
                      disabled={Boolean(lockReason)}
                    />
                  </span>
                </li>
              )
            })}
          </ul>
          {onNewEnvironment && (
            <>
              <div role="separator" className="mx-1 my-1 border-t border-neutral-500/20" />
              <PopoverButton
                as="button"
                type="button"
                onClick={onNewEnvironment}
                className={clsx(
                  'flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-xs text-emerald-700 transition-colors focus:outline-none max-md:py-3 dark:text-emerald-400',
                  MENU_LIT_ON_HOVER,
                  'data-[focus]:bg-zinc-100 dark:data-[focus]:bg-zinc-700'
                )}
              >
                {/* As wide as the dots above, so its label lines up with the names */}
                <span aria-hidden className="flex w-[7px] shrink-0 justify-center">
                  <FaPlus className="shrink-0 text-[9px]" />
                </span>
                New environment
                {newEnvironmentPlan && <PlanLabel plan={newEnvironmentPlan} size="sm" />}
              </PopoverButton>
            </>
          )}
        </PopoverPanel>
      </Transition>
    </Popover>
  )
}
