'use client'

import { LockboxType } from '@/apollo/graphql'
import { RevealError, boxExpiryString, revealBox } from '@/utils/lockbox'
import { useEffect, useState } from 'react'
import { Button } from '../common/Button'
import CopyButton from '../common/CopyButton'
import { Alert } from '../common/Alert'
import { Card } from '../common/Card'
import { toast } from 'react-toastify'
import { decryptBox } from '@/utils/crypto'
import clsx from 'clsx'
import { HumanCheck } from '../common/humanCheck/HumanCheck'
import { useHumanCheck } from '@/hooks/useHumanCheck'
import { HUMAN_CHECK_ACTIONS, isHumanCheckError } from '@/utils/humanCheck'

export const LockboxViewer = (props: { box: LockboxType }) => {
  const { box } = props

  const expiryDescription = boxExpiryString(
    box.expiresAt,
    box.allowedViews ? box.allowedViews - box.views : undefined
  )

  const [key, setKey] = useState('')

  const [secret, setSecret] = useState('')

  const [loading, setLoading] = useState(false)

  // The optional human check, needed to open a box unless passed recently
  const revealHumanCheck = useHumanCheck(HUMAN_CHECK_ACTIONS.lockboxOpen)

  useEffect(() => {
    if (window.location.hash) {
      setKey(window.location.hash.replace('#', ''))
    }
  }, [])

  const handleOpenBox = async () => {
    // The decryption key lives in the URL fragment and never reaches the server.
    // It must be a 64-char hex seed; if it's missing or malformed, decryption
    // can't succeed — so bail out BEFORE revealing, otherwise we'd consume the
    // box's only view and destroy the secret before it is shown.
    if (!/^[0-9a-f]{64}$/i.test(key)) {
      toast.error('This link is missing or has an invalid decryption key. Please check the full link.')
      return
    }

    setLoading(true)
    try {
      // Reveal consumes the view server-side and returns the payload (the GET
      // used to render this page carries metadata only).
      const revealed = await revealHumanCheck.protect((token) => revealBox(box.id, token))
      const boxData: { text: string } = JSON.parse(await decryptBox(revealed.data.data, key))
      setSecret(boxData.text)
    } catch (err) {
      // Human check problems are shown next to the check
      if (err instanceof RevealError && err.status === 429) {
        toast.error('Too many requests. Please try again in a minute.')
      } else if (!isHumanCheckError(err)) {
        toast.error(
          'Something went wrong while opening this box. Please check the link and try again!'
        )
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col flex-1">
      <div className="w-full flex-1 min-h-0 flex flex-col justify-center">
        {/* Header - compact when secret is shown */}
        <div className={clsx('text-center flex-shrink-0', secret ? 'py-4' : 'py-8 md:py-16')}>
          <h1 className={clsx('font-semibold', secret ? 'text-2xl' : 'text-3xl md:text-4xl')}>
            Lockbox
          </h1>
          {!secret && (
            <p className="text-neutral-500 text-base md:text-lg mt-2 max-w-lg mx-auto">
              You&apos;ve received a secret via Phase Lockbox, secured with Zero-Trust encryption.
            </p>
          )}
        </div>

        {/* Content */}
        {secret ? (
          <div className="flex-shrink min-h-0 flex flex-col p-4 relative group font-mono text-sm break-all ring-1 ring-inset ring-neutral-500/40 bg-zinc-200 dark:bg-zinc-800 rounded-lg ph-no-capture shadow-2xl">
            <div className="absolute right-2 top-3.5 z-10 bg-zinc-200 dark:bg-zinc-800 rounded-bl-lg pl-2 pb-2">
              <CopyButton value={secret} />
            </div>
            <div className="flex-1 overflow-y-auto pt-8 px-2 whitespace-pre-wrap">{secret}</div>
          </div>
        ) : (
          <div className="space-y-4 max-w-md mx-auto w-full">
            <Card>
              <div className="px-2 py-12 md:px-10 md:py-16 rounded-lg flex flex-col items-center justify-center">
                <HumanCheck control={revealHumanCheck} className="pb-6" />
                <Button
                  variant="primary"
                  isLoading={loading}
                  disabled={revealHumanCheck.awaitingVisitor}
                  onClick={handleOpenBox}
                >
                  View Secret
                </Button>
              </div>
            </Card>

            <Alert variant="info" icon={true} size="sm">
              {expiryDescription}
            </Alert>
          </div>
        )}
      </div>
    </div>
  )
}
