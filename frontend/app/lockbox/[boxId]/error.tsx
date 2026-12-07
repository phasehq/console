'use client' // Error components must be Client components

import { useEffect } from 'react'
import { LockboxMessage } from '@/components/lockbox/LockboxMessage'

export default function Error({ error, reset }: { error: Error; reset: () => void }) {
  useEffect(() => {
    console.error(error)
  }, [error])

  return <LockboxMessage message="This box has either expired or doesn't exist!" />
}
