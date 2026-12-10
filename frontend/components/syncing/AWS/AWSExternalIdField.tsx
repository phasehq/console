import { ReactNode } from 'react'
import CopyButton from '@/components/common/CopyButton'
import Spinner from '@/components/common/Spinner'

/** The External ID Phase generated for a credential: shown to copy into the
 * role's trust policy, never typed in. */
export const AWSExternalIdField = (props: {
  externalId: string | null
  /** Shown in place of the ID when there is none to show */
  placeholder?: string
  action?: ReactNode
  children?: ReactNode
}) => {
  const { externalId, placeholder, action, children } = props

  return (
    <div className="space-y-2 w-full">
      <label className="block text-neutral-500 text-xs" htmlFor="aws-external-id">
        EXTERNAL ID
      </label>
      <div className="flex items-center justify-between gap-2 w-full bg-zinc-100 dark:bg-zinc-800 ring-1 ring-inset ring-neutral-500/40 rounded-md p-px">
        {externalId === null ? (
          <div className="px-3 py-2">
            <Spinner size="sm" />
          </div>
        ) : (
          <input
            id="aws-external-id"
            type="text"
            readOnly
            value={externalId}
            placeholder={placeholder}
            className="custom w-full font-mono text-sm text-zinc-800 dark:text-white bg-zinc-100 dark:bg-zinc-800 rounded-md"
          />
        )}
        <div className="flex items-center shrink-0">
          {externalId && <CopyButton value={externalId} buttonVariant="ghost" />}
          {action}
        </div>
      </div>
      {children && <div className="text-neutral-500 text-xs">{children}</div>}
    </div>
  )
}
