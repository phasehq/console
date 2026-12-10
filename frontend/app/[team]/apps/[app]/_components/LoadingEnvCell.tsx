import clsx from 'clsx'
import { GRID_CELL_BASE } from './gridColumns'

/** A shown env's cell while it is still decrypting: what it holds isn't known yet */
export const LoadingEnvCell = ({ envName }: { envName?: string | null }) => (
  <td className={clsx(GRID_CELL_BASE, 'text-center align-middle')} title={`Loading ${envName}…`}>
    <span className="mx-auto block h-1.5 w-1.5 animate-pulse rounded-full bg-neutral-500/40" />
  </td>
)
