import { EnvironmentType } from '@/apollo/graphql'
import clsx from 'clsx'
import { FaCircle } from 'react-icons/fa6'
import { envColor } from '@/utils/environment'

/** An env's name after its colour dot, as the grid's tabs show it */
export const EnvLabel = ({
  env,
  className,
}: {
  env: Partial<EnvironmentType>
  className?: string
}) => (
  <span className={clsx('flex min-w-0 items-center gap-1.5', className)}>
    <span
      aria-hidden
      className="h-1.5 w-1.5 shrink-0 rounded-full"
      style={{ backgroundColor: envColor(env) }}
    />
    <span className="truncate">{env.name}</span>
  </span>
)

/** An env's name after its colour dot, in a pill: one of several envs something is in */
export const EnvChip = ({ env }: { env?: Partial<EnvironmentType> }) =>
  env ? (
    <span className="flex min-w-0 items-center gap-1 rounded-full bg-zinc-500/10 px-1.5 py-0.5 font-sans text-3xs font-medium text-zinc-700 dark:text-zinc-300">
      <FaCircle className="shrink-0 text-[6px]" style={{ color: envColor(env) }} />
      <span className="truncate">{env.name}</span>
    </span>
  ) : null
