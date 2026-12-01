import { Button, ButtonSize } from '../../common/Button'
import clsx from 'clsx'
import { useState, useRef } from 'react'
import { FaHashtag } from 'react-icons/fa6'
import GenericDialog from '@/components/common/GenericDialog'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'

export const CommentDialog = (props: {
  secretId: string
  secretName: string
  comment: string
  handlePropertyChange: Function
  userCanUpdateSecrets: boolean
  /** A fixed "Comment" label (the comment shows in the tooltip) instead of the comment text */
  compact?: boolean
  /** Breakpoint from which the button shows its text label */
  labelFrom?: LabelFrom
  size?: ButtonSize
}) => {
  const {
    secretId,
    secretName,
    comment,
    handlePropertyChange,
    userCanUpdateSecrets,
    compact,
    labelFrom = '2xl',
    size,
  } = props

  const [commentValue, setCommentValue] = useState<string>(comment)

  const dialogRef = useRef<{ closeModal: () => void }>(null)

  const closeModal = () => dialogRef.current?.closeModal()

  const handleClose = () => {
    handlePropertyChange(secretId, 'comment', commentValue)
    closeModal()
  }

  return (
    <>
      <GenericDialog
        ref={dialogRef}
        title={comment || `Update ${secretName} comment`}
        dialogTitle={
          <h3 className="text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
            Update{' '}
            <span className="font-mono ph-no-capture">{secretName}</span>{' '}
            comment
          </h3>
        }
        buttonVariant="menu"
        buttonContent={
          <>
            <span className={iconBoxClass(size)}>
              <FaHashtag className={clsx(comment && 'text-emerald-500 ')} />
            </span>
            <span className={clsx(labelClass(labelFrom, size), 'max-w-[24ch] truncate')}>
              {(!compact && comment) || 'Comment'}
            </span>
          </>
        }
        buttonProps={{ tabIndex: -1, classString: 'min-w-0', size }}
        buttonWrapperClass="min-w-0"
      >
        <div className="pt-4 ph-no-capture">
          <textarea
            rows={5}
            value={commentValue}
            className="w-full"
            onChange={(e) => setCommentValue(e.target.value)}
            disabled={!userCanUpdateSecrets}
          ></textarea>
        </div>

        <div className="flex justify-end pt-3">
          <Button variant="secondary" onClick={handleClose}>
            Done
          </Button>
        </div>
      </GenericDialog>
    </>
  )
}
