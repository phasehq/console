import clsx from 'clsx'
import { forwardRef, type ReactNode } from 'react'
import Spinner from './Spinner'
import type { LogoComponent } from './logos/types'

export type ButtonVariant =
  | 'primary'
  | 'secondary'
  | 'warning'
  | 'danger'
  | 'success'
  | 'filled'
  | 'outline'
  | 'ghost'
  | 'menu'
  | 'text'
  | 'textWarning'

export type ButtonSize = 'md' | 'lg'

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  classString?: string
  children?: ReactNode
  iconPosition?: 'left' | 'right'
  isLoading?: boolean
  icon?: LogoComponent
}

const variantStyles: Record<ButtonVariant, string> = {
  primary:
    'rounded-full bg-zinc-900 py-1 px-3 text-white hover:bg-zinc-700 dark:bg-emerald-400/10 dark:text-emerald-400 dark:ring-1 dark:ring-inset dark:ring-emerald-400/20 dark:hover:bg-emerald-400/10 dark:hover:text-emerald-300 dark:hover:ring-emerald-300',
  warning:
    'rounded-full bg-amber-700 py-1 px-3 text-white hover:bg-amber-600 dark:bg-amber-400/10 dark:text-amber-400 dark:ring-1 dark:ring-inset dark:ring-amber-400/20 dark:hover:bg-amber-400/10 dark:hover:text-amber-300 dark:hover:ring-amber-300',
  danger:
    'rounded-full bg-red-700 py-1 px-3 text-white hover:bg-red-600 dark:bg-red-400/10 dark:text-red-400 dark:ring-1 dark:ring-inset dark:ring-red-400/20 dark:hover:bg-red-400/10 dark:hover:text-red-300 dark:hover:ring-red-300',
  // An approving action: green in light mode too, where primary is black.
  success:
    'rounded-full bg-emerald-700 py-1 px-3 text-white hover:bg-emerald-600 dark:bg-emerald-400/10 dark:text-emerald-400 dark:ring-1 dark:ring-inset dark:ring-emerald-400/20 dark:hover:bg-emerald-400/10 dark:hover:text-emerald-300 dark:hover:ring-emerald-300',
  secondary:
    'rounded-full bg-zinc-100 py-1 px-3 text-zinc-900 hover:bg-zinc-200 ring-1 ring-zinc-300 dark:bg-zinc-800/40 dark:text-zinc-400 dark:ring-1 dark:ring-inset dark:ring-zinc-800 dark:hover:bg-zinc-800 dark:hover:text-zinc-300',
  filled:
    'rounded-full bg-zinc-900 py-1 px-3 text-white hover:bg-zinc-700 dark:bg-emerald-500 dark:text-white dark:hover:bg-emerald-400',
  outline:
    'rounded-full py-1 px-3 text-zinc-700 ring-1 ring-inset ring-zinc-900/10 hover:bg-zinc-900/2.5 hover:text-zinc-900 dark:text-zinc-400 dark:ring-white/10 dark:hover:bg-white/5 dark:hover:text-white',
  ghost:
    'rounded-full py-1 px-3 text-zinc-700 hover:bg-zinc-900/2.5 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/5 dark:hover:text-white',
  // Flat until pointed at, then a step lighter than its surface, as a menu's rows are
  menu: 'rounded-full py-1 px-3 text-neutral-600 hover:bg-white/60 hover:text-zinc-900 dark:text-neutral-400 dark:hover:bg-white/10 dark:hover:text-zinc-100',
  text: 'text-emerald-500 hover:text-emerald-600 dark:text-emerald-400 dark:hover:text-emerald-500',
  // The text link in amber, for actions inside warning panels.
  textWarning: 'text-amber-700 hover:text-amber-800 dark:text-amber-400 dark:hover:text-amber-500',
}

const sizeStyles: Record<ButtonSize, { text: string; icon: string; gap: string }> = {
  md: { text: 'text-xs', icon: 'size-3.5', gap: 'gap-1' },
  lg: { text: 'text-sm', icon: 'size-5', gap: 'gap-2' },
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'primary',
    size = 'md',
    classString,
    children,
    isLoading,
    icon,
    iconPosition = 'left',
    ...rest
  },
  ref
) {
  const Icon = icon
  const spinnerColor = () => {
    switch (variant) {
      case 'primary':
      case 'success':
        return 'emerald'
      case 'danger':
        return 'red'
      case 'warning':
      case 'textWarning':
        return 'amber'
      case 'secondary':
      case 'outline':
      case 'ghost':
      case 'menu':
        return 'neutral'
      default:
        return 'emerald'
    }
  }

  const computedClassName = clsx(
    'inline-flex justify-center items-center max-w-full overflow-hidden font-medium transition-all ease-in-out whitespace-nowrap',
    sizeStyles[size].text,
    sizeStyles[size].gap,
    variantStyles[variant],
    classString,
    (rest.disabled || isLoading) && 'opacity-60 pointer-events-none'
  )

  return (
    // After the caller's props: a button that is loading is disabled whatever they pass, so a
    // form cannot be sent a second time through it.
    <button ref={ref} className={computedClassName} {...rest} disabled={rest.disabled || isLoading}>
      {!isLoading && Icon && iconPosition === 'left' && (
        <Icon className={clsx(sizeStyles[size].icon, 'shrink-0')} />
      )}

      {isLoading && <Spinner size="sm" color={spinnerColor()} />}
      {children}
      {!isLoading && Icon && iconPosition === 'right' && (
        <Icon className={clsx(sizeStyles[size].icon, 'shrink-0')} />
      )}
    </button>
  )
})
