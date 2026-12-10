import { ButtonSize } from '@/components/common/Button'

/** From which width a menu button's label shows beside its icon */
export type LabelFrom = 'always' | 'xl' | '2xl' | 'never'

export const labelClass = (from: LabelFrom, size: ButtonSize = 'md') =>
  [
    { always: 'block', xl: 'hidden xl:block', '2xl': 'hidden 2xl:block', never: 'hidden' }[from],
    size === 'sm' ? 'text-2xs' : 'text-xs',
  ].join(' ')

/** The icon's box: a text line's height, so every button in a menu matches */
export const iconBoxClass = (size: ButtonSize = 'md') =>
  size === 'sm' ? 'flex h-5 items-center' : 'flex h-6 items-center'
