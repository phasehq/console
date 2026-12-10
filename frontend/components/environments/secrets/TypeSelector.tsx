import { ApiSecretTypeChoices } from '@/apollo/graphql'
import clsx from 'clsx'
import { FaKey, FaLock, FaCog } from 'react-icons/fa'
import { useRef, useEffect, useState, useCallback } from 'react'

export const SECRET_TYPES = [
  { value: ApiSecretTypeChoices.Config, label: 'Config', icon: FaCog },
  { value: ApiSecretTypeChoices.Secret, label: 'Secret', icon: FaKey },
  { value: ApiSecretTypeChoices.Sealed, label: 'Sealed', icon: FaLock },
] as const

export const TypeSelector = ({
  currentType,
  onChange,
  disabled,
  condensed,
  labelled,
}: {
  currentType: ApiSecretTypeChoices
  onChange: (type: ApiSecretTypeChoices) => void
  disabled?: boolean
  /** Segments as tall as a menu item, icon-only unless labelled (e.g. in a value's menu) */
  condensed?: boolean
  /** Labels at every width, the segments sharing the width (e.g. in a menu) */
  labelled?: boolean
}) => {
  const isLocked = currentType === ApiSecretTypeChoices.Sealed && disabled
  const containerRef = useRef<HTMLDivElement>(null)
  const buttonRefs = useRef<(HTMLButtonElement | null)[]>([])

  const [indicator, setIndicator] = useState<{
    left: number
    width: number
    slide: boolean
  } | null>(null)

  // The active segment's place; none while hidden (a closed menu), which would measure 0
  const measure = useCallback(() => {
    const activeIndex = SECRET_TYPES.findIndex((t) => t.value === currentType)
    const btn = buttonRefs.current[activeIndex]
    const container = containerRef.current
    if (!btn || !container) return null
    const containerRect = container.getBoundingClientRect()
    if (containerRect.width === 0) return null
    const btnRect = btn.getBoundingClientRect()
    return { left: btnRect.left - containerRect.left, width: btnRect.width }
  }, [currentType])

  // A type picked in view slides the pill over
  useEffect(() => {
    const place = measure()
    if (place) setIndicator({ ...place, slide: true })
  }, [measure])

  // Shown again or resized (the labels collapse to icons below 2xl): the pill is put in place, not
  // slid there. A place already held keeps its slide
  useEffect(() => {
    const container = containerRef.current
    if (!container || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      const place = measure()
      if (!place) return
      setIndicator((current) =>
        current && current.left === place.left && current.width === place.width
          ? current
          : { ...place, slide: false }
      )
    })
    observer.observe(container)
    return () => observer.disconnect()
  }, [measure])

  const activeBgColor =
    currentType === ApiSecretTypeChoices.Sealed
      ? 'bg-red-500/20'
      : currentType === ApiSecretTypeChoices.Config
        ? 'bg-blue-500/20'
        : 'bg-zinc-100 dark:bg-zinc-600'

  return (
    <div
      ref={containerRef}
      className={clsx(
        'relative flex items-center gap-0.5 rounded-full bg-zinc-300/60 dark:bg-zinc-900/40 p-0.5 font-sans',
        labelled && 'w-full'
      )}
    >
      {indicator && (
        <div
          className={clsx(
            'absolute rounded-full',
            indicator.slide && 'transition-all duration-200 ease-in-out',
            activeBgColor
          )}
          style={{
            left: indicator.left,
            width: indicator.width,
            top: 2,
            bottom: 2,
          }}
        />
      )}
      {SECRET_TYPES.map(({ value, label, icon: Icon }, index) => {
        const isActive = currentType === value
        const isDisabled = disabled || (isLocked && value !== ApiSecretTypeChoices.Sealed)

        return (
          <button
            key={value}
            ref={(el) => { buttonRefs.current[index] = el }}
            type="button"
            disabled={isDisabled}
            onClick={() => !isDisabled && onChange(value)}
            title={
              isLocked && value !== ApiSecretTypeChoices.Sealed
                ? 'Sealed secrets cannot be unsealed'
                : `Change secret type to ${label}`
            }
            className={clsx(
              'relative z-[1] flex items-center gap-1 rounded-full text-2xs font-medium transition-colors duration-200',
              labelled && 'flex-1 justify-center',
              condensed ? 'px-1.5' : 'px-2 py-1 2xl:py-1.5',
              isActive
                ? value === ApiSecretTypeChoices.Sealed
                  ? 'text-red-600 dark:text-red-400'
                  : value === ApiSecretTypeChoices.Config
                    ? 'text-blue-600 dark:text-blue-400'
                    : 'text-zinc-800 dark:text-zinc-200'
                : 'text-zinc-500 hover:text-zinc-700 dark:hover:text-zinc-300',
              isDisabled && 'opacity-50 cursor-not-allowed'
            )}
          >
            <Icon className={condensed ? 'text-2xs' : 'text-3xs'} />
            {(labelled || !condensed) && (
              <span className={labelled ? undefined : 'hidden 2xl:block'}>{label}</span>
            )}
          </button>
        )
      })}
    </div>
  )
}
