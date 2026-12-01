import React, { ReactNode, useEffect, useState } from 'react'
import clsx from 'clsx'
import { FaCopy } from 'react-icons/fa'
import { Button, ButtonSize, ButtonVariant } from './Button'

type CopyButtonProps = {
  value: string
  defaultHidden?: boolean
  children?: ReactNode
  buttonVariant?: ButtonVariant
  size?: ButtonSize
  title?: string
  /** Called once the value is on the clipboard */
  onCopy?: () => void
  /**
   * How a copy shows: "Copied!" in the content's place, or the content turning green for a
   * moment, for an icon too small to hold the word
   */
  feedback?: 'text' | 'color'
}

const CopyButton: React.FC<CopyButtonProps> = ({
  value,
  children,
  buttonVariant,
  size,
  title,
  onCopy,
  feedback = 'text',
}) => {
  const [copyCount, setCopyCount] = useState(0)
  const copied = copyCount > 0

  const variant = buttonVariant || 'outline'

  useEffect(() => {
    if (copyCount > 0) {
      const timeout = setTimeout(() => setCopyCount(0), 1000)
      return () => {
        clearTimeout(timeout)
      }
    }
  }, [copyCount])

  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      title={title || 'Copy to clipboard'}
      onClick={() => {
        window.navigator.clipboard.writeText(value).then(() => {
          setCopyCount((count) => count + 1)
          onCopy?.()
        })
      }}
    >
      {/* min-w-0 + truncate: when the button is squeezed, cut long values off at the end
          instead of clipping them on both sides around the center */}
      <div className="relative flex min-w-0 items-center justify-center">
        <div
          aria-hidden={copied && feedback === 'text'}
          className={clsx(
            'pointer-events-none min-w-0 truncate transition duration-300',
            copied &&
              (feedback === 'text'
                ? '-translate-y-1.5 opacity-0'
                : 'text-emerald-600 dark:text-emerald-400')
          )}
        >
          {children || (
            <div className="flex items-center gap-0.5">
              <FaCopy className="h-4 w-4 transition-colors" />
              <span>Copy</span>
            </div>
          )}
        </div>
        {feedback === 'text' && (
          <span
            aria-hidden={!copied}
            className={clsx(
              'pointer-events-none absolute inset-0 flex items-center justify-center text-emerald-600 dark:text-emerald-400 transition duration-300',
              !copied && 'translate-y-1.5 opacity-0'
            )}
          >
            Copied!
          </span>
        )}
      </div>
    </Button>
  )
}

export default CopyButton
