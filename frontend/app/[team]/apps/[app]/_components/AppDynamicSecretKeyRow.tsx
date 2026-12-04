'use client'

import { DynamicSecretType, EnvironmentType } from '@/apollo/graphql'
import clsx from 'clsx'
import { memo, useContext } from 'react'
import { MissingCell } from './MissingCell'
import { GroupSetUpContext, SetUpCell } from './GroupSetUp'
import {
  GRID_CELL_BASE,
  GRID_KEY_CELL,
  GRID_KEY_ROW_HOVER,
  GRID_ROW_BG,
  GRID_TRAILING_CELL,
  NEW_ENV_CELL,
  GROUP_ACCENT,
  ROW_GUTTER_WIDTH,
  GridColumn,
} from './gridColumns'
import { DeletedEnvCell } from './DeletedEnvCell'
import { LoadingEnvCell } from './LoadingEnvCell'

interface AppDynamicSecretKeyRowProps {
  index: number
  /** Folder depth below the grid's root, for the tree indent */
  depth: number
  keyName: string
  /** Per-env presence of the parent dynamic secret. */
  envs: Array<{ env: EnvironmentType; dynamicSecret: DynamicSecretType | null }>
  /** The dynamic secret's name */
  name: string
  /** Envs whose own of this name maps other keys, in a group of its own */
  otherKeysEnvIds: readonly string[]
  columns: GridColumn[]
}

/**
 * One key from a dynamic secret's key_map. Values are minted on lease, so
 * there's nothing to edit — each env column shows whether a lease there
 * returns this key: the group's envs all map the same keys.
 */
const AppDynamicSecretKeyRowBase = ({
  index,
  depth,
  keyName,
  envs,
  name,
  otherKeysEnvIds,
  columns,
}: AppDynamicSecretKeyRowProps) => {
  const groupSetUp = useContext(GroupSetUpContext)
  const setUpIn = new Set(envs.flatMap(({ env, dynamicSecret }) => (dynamicSecret ? [env.id] : [])))

  return (
    <tr className="group bg-zinc-100 dark:bg-zinc-800">
      <td className={clsx(GRID_CELL_BASE, GRID_KEY_CELL, GRID_ROW_BG, GRID_KEY_ROW_HOVER, GROUP_ACCENT)}>
        <div className="flex h-full items-center gap-2 px-2 py-2 font-mono text-zinc-900 ph-no-capture dark:text-zinc-100">
          <span
            className={clsx(
              'shrink-0 text-center font-mono text-2xs text-neutral-500',
              ROW_GUTTER_WIDTH
            )}
            style={depth ? { marginLeft: `${depth}rem` } : undefined}
          >
            {index + 1}
          </span>
          {/* Matches the key input typography in AppSecretRow */}
          <div className="min-w-0 flex-1 truncate pl-2 text-2xs font-medium tracking-wide 2xl:text-xs">
            {keyName}
          </div>
        </div>
      </td>
      {columns.map((column) => {
        const { env } = column
        if (column.deleted) return <DeletedEnvCell key={env.id} column={column} />

        // A shown env still decrypting
        if (!column.checked) return <LoadingEnvCell key={env.id} envName={env.name} />

        if (!setUpIn.has(env.id)) {
          return (
            <td key={env.id} className={GRID_CELL_BASE}>
              {groupSetUp?.envIds.has(env.id) ? (
                <SetUpCell setUp={groupSetUp} envId={env.id} envName={env.name} />
              ) : (
                <MissingCell
                  title={
                    otherKeysEnvIds.includes(env.id)
                      ? `${name} maps other keys in ${env.name}`
                      : `This dynamic secret isn't set up in ${env.name}`
                  }
                />
              )}
            </td>
          )
        }

        return (
          <td
            key={env.id}
            className={clsx(GRID_CELL_BASE, 'whitespace-nowrap px-3 text-center')}
            title={`Generated on lease in ${env.name}`}
          >
            <div className="truncate">
              {/* Values are minted on lease — the mask is a placeholder */}
              <span className="select-none text-3xs tracking-widest text-neutral-500">••••••</span>
            </div>
          </td>
        )
      })}
      <td className={clsx(GRID_CELL_BASE, GRID_TRAILING_CELL, GRID_ROW_BG)} {...NEW_ENV_CELL} />
    </tr>
  )
}

// envs/columns identities only change on a data publish or column change
export const AppDynamicSecretKeyRow = memo(
  AppDynamicSecretKeyRowBase,
  (prev, next) =>
    prev.index === next.index &&
    prev.depth === next.depth &&
    prev.keyName === next.keyName &&
    prev.envs === next.envs &&
    prev.name === next.name &&
    prev.otherKeysEnvIds === next.otherKeysEnvIds &&
    prev.columns === next.columns
)
