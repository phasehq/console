import { headers } from 'next/headers'
import { LockboxType } from '@/apollo/graphql'
import { LockboxMessage } from '@/components/lockbox/LockboxMessage'
import { LockboxViewer } from '@/components/lockbox/LockboxViewer'
import { LockboxFetchError, getBox } from '@/utils/lockbox'

export default async function Lockbox(props: { params: Promise<{ boxId: string }> }) {
  const params = await props.params
  const requestHeaders = await headers()

  let box: LockboxType
  try {
    box = await getBox(params.boxId, requestHeaders.get('x-real-ip'))
  } catch (err) {
    // Rate limited: the box may well exist, so don't say it's gone. Rendered
    // here because Next.js hides a server error's details from error.tsx.
    if (err instanceof LockboxFetchError && err.status === 429) {
      return <LockboxMessage message="Too many requests. Please try again in a minute." />
    }
    throw err
  }

  return (
    <div className="min-h-screen w-full text-black dark:text-white flex flex-col">
      <div className="flex-1 flex flex-col w-full max-w-6xl mx-auto p-4 md:p-8">
        <LockboxViewer box={box} />
      </div>
    </div>
  )
}
