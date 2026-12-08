import { EnvironmentType } from '@/apollo/graphql'
import clsx from 'clsx'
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
