import clsx from 'clsx'
import { envColor } from '@/utils/environment'
import { EnvEntry } from './EnvValueCell'

const nameList = (entries: EnvEntry[]) => entries.map((entry) => entry.env.name).join(', ')

/**
 * Which envs hold a key, one dot each in the grid's order: filled in the env's colour where it has
 * a value, a grey ring where it has none. Dots line up down the rows, so a gap in one env reads as
 * a broken column
 */
export const EnvPresence = ({
  envs,
  pendingEnvIds,
  className,
}: {
  envs: EnvEntry[]
  /** Envs still decrypting: not known yet, so neither filled nor a ring */
  pendingEnvIds: ReadonlySet<string>
  className?: string
}) => {
  const known = envs.filter((entry) => !pendingEnvIds.has(entry.env.id!))
  const has = known.filter((entry) => entry.secret)
  const lacks = known.filter((entry) => !entry.secret)
  const label = [
    has.length > 0 && `In ${nameList(has)}`,
    lacks.length > 0 && `missing in ${nameList(lacks)}`,
  ]
    .filter(Boolean)
    .join('; ')

  return (
    <div role="img" aria-label={label} className={clsx('flex flex-wrap gap-1', className)}>
      {envs.map(({ env, secret }) => {
        const pending = pendingEnvIds.has(env.id!)
        return (
          <span
            key={env.id}
            className={clsx(
              'size-1.5 rounded-full',
              pending
                ? 'bg-zinc-300 dark:bg-zinc-700'
                : secret
                  ? // A default colour from the env's name can be near black or white: the edge keeps it in view
                    'ring-1 ring-zinc-900/15 dark:ring-white/20'
                  : 'border border-zinc-400 dark:border-zinc-500'
            )}
            style={!pending && secret ? { backgroundColor: envColor(env) } : undefined}
          />
        )
      })}
    </div>
  )
}
