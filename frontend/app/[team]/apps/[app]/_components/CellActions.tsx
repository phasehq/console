'use client'

import {
  ReactNode,
  RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'
import clsx from 'clsx'
import { IconType } from 'react-icons'
import { MENU_SURFACE } from '@/components/common/menuStyles'

/**
 * Where a key's and a value's actions show, a prototype switch (?actions=): the menu that rises
 * over the row above on hover (tray), the frequent ones inside the cell and the rest in a menu
 * (inline), or a toolbar under the field once it is clicked (focus).
 */
export type CellActionsMode = 'tray' | 'inline' | 'focus'

export const parseCellActionsMode = (param: string | null | undefined): CellActionsMode =>
  param === 'inline' || param === 'focus' ? param : 'tray'

type MenuPlace = { x: number; y: number; alignRight: boolean; anchorTop?: number }

/** A cell's menu, opened from its ⋯ button or at the pointer by a right-click */
export const useCellMenu = () => {
  const [place, setPlace] = useState<MenuPlace | null>(null)
  // Mounted from the first open on: its dialogs must outlive the menu closing
  const [mounted, setMounted] = useState(false)
  const openAt = useCallback((x: number, y: number) => {
    setMounted(true)
    setPlace({ x, y, alignRight: false })
  }, [])
  const openFrom = useCallback((anchor: HTMLElement) => {
    const rect = anchor.getBoundingClientRect()
    setMounted(true)
    setPlace({ x: rect.right, y: rect.bottom + 4, alignRight: true, anchorTop: rect.top - 4 })
  }, [])
  const close = useCallback(() => setPlace(null), [])
  return { place, mounted, openAt, openFrom, close }
}

export type CellMenuState = ReturnType<typeof useCellMenu>

// Rows: the menu's own buttons, and the dialog buttons wrapped in a div by GenericDialog
const ROWS =
  '[&>button]:w-full [&>button]:justify-start [&>button]:gap-2 [&>button]:rounded [&>div]:w-full [&>div>button]:w-full [&>div>button]:justify-start [&>div>button]:gap-2 [&>div>button]:rounded'

export const CellMenu = ({
  menu,
  label,
  anchorRef,
  children,
}: {
  menu: CellMenuState
  label: string
  /** The ⋯ button: pressing it again closes the menu rather than reopening it */
  anchorRef?: RefObject<HTMLElement | null>
  children: ReactNode
}) => {
  const { place, mounted, close } = menu
  const ref = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null)

  // Kept inside the window: it opens upwards or further left where it would run off
  useLayoutEffect(() => {
    const panel = ref.current
    if (!place || !panel) {
      setPosition(null)
      return
    }
    const { width, height } = panel.getBoundingClientRect()
    const left = Math.min(
      Math.max(8, place.alignRight ? place.x - width : place.x),
      window.innerWidth - 8 - width
    )
    let top = place.y
    if (top + height > window.innerHeight - 8)
      top = Math.max(8, (place.anchorTop ?? place.y) - height)
    setPosition({ left, top })
  }, [place])

  useEffect(() => {
    if (!place) return
    const outside = (target: EventTarget | null) =>
      !ref.current?.contains(target as Node) && !anchorRef?.current?.contains(target as Node)
    const onPointerDown = (e: MouseEvent) => outside(e.target) && close()
    const onKeyDown = (e: KeyboardEvent) => e.key === 'Escape' && close()
    // Only a scroll that moves the cell: a field scrolling its own text doesn't
    const onScroll = (e: Event) => {
      const anchor = anchorRef?.current
      if (anchor && e.target instanceof Node && !e.target.contains(anchor)) return
      if (outside(e.target)) close()
    }
    document.addEventListener('mousedown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', close)
    return () => {
      document.removeEventListener('mousedown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', close)
    }
  }, [place, close, anchorRef])

  if (!mounted) return null
  return createPortal(
    <div
      ref={ref}
      role="menu"
      aria-label={label}
      className={clsx(
        'fixed z-50 flex w-56 flex-col gap-px rounded-md p-1 font-sans',
        MENU_SURFACE,
        ROWS,
        !place && 'hidden'
      )}
      // Measured out of sight first, then placed
      style={position ?? { left: -9999, top: 0 }}
      // An item's click closes the menu; a dialog it opened stays, as the menu stays mounted
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('button')) close()
      }}
    >
      {children}
    </div>,
    document.body
  )
}

export const CellMenuItem = ({
  icon: Icon,
  label,
  onClick,
  danger,
}: {
  icon: IconType
  label: string
  onClick: () => void
  danger?: boolean
}) => (
  <button
    type="button"
    role="menuitem"
    onClick={onClick}
    className={clsx(
      'inline-flex items-center px-2 py-0.5 text-2xs font-medium transition-colors',
      danger
        ? 'text-red-600 hover:bg-red-500/10 dark:text-red-400'
        : 'text-neutral-600 hover:bg-white/60 hover:text-zinc-900 dark:text-neutral-400 dark:hover:bg-white/10 dark:hover:text-zinc-100'
    )}
  >
    <span className="flex h-5 items-center">
      <Icon className="shrink-0" />
    </span>
    {label}
  </button>
)

export const CellMenuDivider = () => (
  <div role="separator" className="mx-1 my-0.5 border-t border-neutral-500/20" />
)

/**
 * Opens the menu at the pointer, except while the field is being edited: that keeps the browser's
 * menu (paste). Events from the cell's dialogs reach it through React's tree; they are not its own
 */
export const useContextMenuOpener = (
  menu: CellMenuState,
  editingRef: RefObject<HTMLElement | null>
) => {
  const wasEditing = useRef(false)
  return {
    onMouseDownCapture: (e: React.MouseEvent) => {
      if (e.currentTarget.contains(e.target as Node))
        wasEditing.current = document.activeElement === editingRef.current
    },
    onContextMenu: (e: React.MouseEvent) => {
      if (!e.currentTarget.contains(e.target as Node) || wasEditing.current || e.shiftKey) return
      e.preventDefault()
      menu.openAt(e.clientX, e.clientY)
    },
  }
}

/**
 * Focus layout: the cell clicked last stays selected, its bar open, until focus or a click lands
 * elsewhere. Its dialogs and menus don't count: they render outside it, and a dialog hands the
 * focus back to its button, which must still be showing
 */
export const useSelectedCell = (rootRef: RefObject<HTMLElement | null>, enabled: boolean) => {
  const [selected, setSelected] = useState(false)
  useEffect(() => {
    if (!enabled || !selected) return
    const elsewhere = (target: EventTarget | null) =>
      target instanceof Element &&
      target !== document.body &&
      !rootRef.current?.contains(target) &&
      !target.closest('[role="dialog"], [role="menu"], #headlessui-portal-root')
    const onFocusIn = (e: FocusEvent) => {
      if (elsewhere(e.target)) setSelected(false)
    }
    const onPointerDown = (e: MouseEvent) => {
      if (elsewhere(e.target)) setSelected(false)
    }
    document.addEventListener('focusin', onFocusIn)
    document.addEventListener('mousedown', onPointerDown, true)
    return () => {
      document.removeEventListener('focusin', onFocusIn)
      document.removeEventListener('mousedown', onPointerDown, true)
    }
  }, [enabled, selected, rootRef])
  const select = useCallback(() => {
    if (enabled) setSelected(true)
  }, [enabled])
  return { selected: enabled && selected, select }
}

/**
 * Keeps a CSS variable on `host` at `target`'s width, so a field can leave room for the buttons
 * that sit over its end
 */
export const useWidthVar = (
  name: string,
  target: RefObject<HTMLElement | null>,
  host: RefObject<HTMLElement | null>,
  active: boolean
) => {
  useLayoutEffect(() => {
    const el = target.current
    const hostEl = host.current
    if (!active || !el || !hostEl) return
    const set = () => hostEl.style.setProperty(name, `${el.offsetWidth}px`)
    set()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(set)
    observer.observe(el)
    return () => observer.disconnect()
  }, [name, target, host, active])
}
