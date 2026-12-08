import { FaBoxOpen } from 'react-icons/fa'

/** A full-page message in place of a box: it is gone, or can't be fetched now. */
export const LockboxMessage = ({ message }: { message: string }) => (
  <div className="h-screen w-full text-black dark:text-white flex flex-col md:gap-16">
    <div className="mx-auto my-auto max-w-6xl p-4 text-center">
      <div className="space-y-2 my-auto">
        <FaBoxOpen className="text-neutral-500/40 size-40 mx-auto" />

        <div className="text-4xl font-semibold">Lockbox</div>
        <div className="text-neutral-500 text-lg">{message}</div>
      </div>
    </div>
  </div>
)
