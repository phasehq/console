'use client'

import clsx from 'clsx'
import { motion } from 'framer-motion'
import { FaExclamationTriangle, FaRedo } from 'react-icons/fa'
import { Button } from '@/components/common/Button'
import type { HumanCheckControl } from '@/hooks/useHumanCheck'

/**
 * Where the optional human check renders, driven by `useHumanCheck`. Renders
 * nothing when the check is off or not needed, and takes no space while the
 * check runs invisibly; it opens smoothly only if the visitor has to interact,
 * or to show a problem.
 *
 * Give spacing as padding in `className` (e.g. "pb-4" above a button), not as
 * margin or a parent's gap, so that it collapses with the widget.
 */
export const HumanCheck = ({
  control,
  className,
}: {
  control: HumanCheckControl
  className?: string
}) => {
  if (!control.active) return null

  return (
    <motion.div
      initial={false}
      animate={
        control.visible
          ? { height: 'auto', opacity: 1, transitionEnd: { overflow: 'visible' } }
          : { height: 0, opacity: 0, overflow: 'hidden' }
      }
      transition={{ duration: 0.25, ease: 'easeOut' }}
      style={{ overflow: 'hidden', height: 0, opacity: 0 }}
      // Fill the parent's width without widening it (some forms size to their content)
      className="w-0 min-w-full"
      data-testid="human-check"
    >
      <div className={clsx('flex w-full flex-col gap-2', className)}>
        <div ref={control.containerRef} className="w-full" />
        {control.message && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-md bg-red-300/30 px-2.5 py-1.5 text-xs text-black ring-1 ring-inset ring-red-500/40 dark:bg-red-400/10 dark:text-red-400"
          >
            <FaExclamationTriangle className="shrink-0" />
            <span className="flex-1">{control.message}</span>
            {control.canRetry && (
              // Negative margins keep the banner as short as its text
              <Button
                type="button"
                variant="ghost"
                icon={FaRedo}
                onClick={control.retry}
                classString="-my-1 -mr-1.5 shrink-0"
              >
                Try again
              </Button>
            )}
          </div>
        )}
      </div>
    </motion.div>
  )
}
