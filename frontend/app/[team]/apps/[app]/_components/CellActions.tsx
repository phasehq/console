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
import { DialogTriggerRole } from '@/components/common/GenericDialog'

/** A press this long on a touchscreen opens a cell's menu, as a right-click does */
export const LONG_PRESS_MS = 500
/** A finger that moves further than this is scrolling, not pressing */
export const LONG_PRESS_SLOP_PX = 10
// A contextmenu event this soon after a press comes from that press (a right-click, a long press);
// with no press before it, from the keyboard (Shift+F10, the Menu key)
const POINTER_MENU_GAP_MS = 1000

/**
 * A cell's field on a touchscreen: a long press on it while it isn't being edited selects no text
 * and shows no callout, as it opens the cell's menu. Once it is focused, its text selects as usual
 */
export const LONG_PRESS_FIELD =
  '[@media(pointer:coarse)]:[&:not(:focus)]:select-none [@media(pointer:coarse)]:[&:not(:focus)]:[-webkit-touch-callout:none]'

/**
 * In a grid that pages sideways (its scroller marked `data-paged`) on a touchscreen, a swipe that
 * starts on a field not being edited moves the grid, not the field's text. A textarea that can't
 * scroll lets the swipe through
 */
export const PAGING_TEXTAREA =
  '[@media(pointer:coarse)]:[[data-paged]_&:not(:focus)]:overflow-hidden'
/** An input scrolls its text whatever its overflow, so it takes no touches: its cell focuses it on a tap (`focusOnTap`) */
export const PAGING_INPUT =
  '[@media(pointer:coarse)]:[[data-paged]_&:not(:focus)]:pointer-events-none'

/** For a PAGING_INPUT's cell: a tap that reaches the cell itself, through the input, edits the input */
export const focusOnTap =
  (inputRef: RefObject<HTMLInputElement | null>) => (e: React.MouseEvent<HTMLElement>) => {
    const input = inputRef.current
    if (!input || e.target !== e.currentTarget) return
    if (getComputedStyle(input).pointerEvents !== 'none') return
    // It's in view: scrolling to it would only page the grid, as the key column sits in the scroll padding
    input.focus({ preventScroll: true })
  }

type MenuPlace = {
  x: number
  y: number
  alignRight: boolean
  anchorTop?: number
  /** Opened from ⋯ beside the cell's own buttons: the menu leaves out what they offer */
  railShown: boolean
  /** Opened from the keyboard: its first item takes the focus, which goes back here as it closes */
  returnFocus?: HTMLElement
}

/** A cell's menu: from its ⋯ button, at the pointer (a right-click, a long press) or the keyboard */
export const useCellMenu = () => {
  const [place, setPlace] = useState<MenuPlace | null>(null)
  // Mounted from the first open on: its dialogs must outlive the menu closing
  const [mounted, setMounted] = useState(false)
  const openAt = useCallback((x: number, y: number) => {
    setMounted(true)
    setPlace({ x, y, alignRight: false, railShown: false })
  }, [])
  /**
   * Under `anchor`. `rail`: the buttons beside it, when the cell shows them (a narrow cell hides
   * them). `returnFocus`: opened from the keyboard, the element the focus goes back to
   */
  const openFrom = useCallback(
    (anchor: HTMLElement, rail?: HTMLElement | null, returnFocus?: HTMLElement) => {
      const rect = anchor.getBoundingClientRect()
      setMounted(true)
      setPlace({
        x: rect.right,
        y: rect.bottom + 4,
        alignRight: true,
        anchorTop: rect.top - 4,
        // A hidden element has no boxes
        railShown: Boolean(rail && rail.getClientRects().length > 0),
        returnFocus,
      })
    },
    []
  )
  const close = useCallback(() => setPlace(null), [])
  return { place, mounted, openAt, openFrom, close }
}

export type CellMenuState = ReturnType<typeof useCellMenu>

// Rows: the menu's own buttons, and the dialog buttons wrapped in a div by GenericDialog
const ROWS =
  '[&>button]:w-full [&>button]:justify-start [&>button]:gap-2 [&>button]:rounded [&>div]:w-full [&>div>button]:w-full [&>div>button]:justify-start [&>div>button]:gap-2 [&>div>button]:rounded'
// A divider only between items: where the items before or after it are left out, so is it
const DIVIDERS =
  '[&>[role=separator]:first-child]:hidden [&>[role=separator]:last-child]:hidden [&>[role=separator]+[role=separator]]:hidden'

const menuItems = (panel: HTMLElement | null) =>
  Array.from(panel?.querySelectorAll<HTMLElement>('button:not([disabled])') ?? [])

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
    if (place.returnFocus) menuItems(panel)[0]?.focus({ preventScroll: true })
  }, [place])

  const returnFocus = place?.returnFocus
  /** Closes it, and from the keyboard hands the focus back to the field it was opened from */
  const dismiss = useCallback(() => {
    close()
    returnFocus?.focus({ preventScroll: true })
  }, [close, returnFocus])

  useEffect(() => {
    if (!place) return
    const outside = (target: EventTarget | null) =>
      !ref.current?.contains(target as Node) && !anchorRef?.current?.contains(target as Node)
    const onPointerDown = (e: MouseEvent) => outside(e.target) && close()
    const onKeyDown = (e: KeyboardEvent) => e.key === 'Escape' && close()
    // The focus moving on elsewhere: a Tab out of a field, a click
    const onFocusIn = (e: FocusEvent) => outside(e.target) && close()
    // Only a scroll that moves the cell: a field scrolling its own text doesn't
    const onScroll = (e: Event) => {
      const anchor = anchorRef?.current
      if (anchor && e.target instanceof Node && !e.target.contains(anchor)) return
      if (outside(e.target)) close()
    }
    document.addEventListener('mousedown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown)
    document.addEventListener('focusin', onFocusIn)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', close)
    return () => {
      document.removeEventListener('mousedown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('focusin', onFocusIn)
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
        DIVIDERS,
        !place && 'hidden'
      )}
      // Measured out of sight first, then placed
      style={position ?? { left: -9999, top: 0 }}
      // An item's click closes the menu; a dialog it opened stays, as the menu stays mounted.
      // Events from those dialogs reach here through React's tree: they are not the menu's own
      onClick={(e) => {
        if (!e.currentTarget.contains(e.target as Node)) return
        if (!(e.target as HTMLElement).closest('button')) return
        close()
        // From the keyboard, the focus goes back to the field, unless the item opened a dialog:
        // that has taken the focus by the next frame
        if (returnFocus)
          requestAnimationFrame(() => {
            const active = document.activeElement
            if (!active || active === document.body || ref.current?.contains(active))
              returnFocus.focus({ preventScroll: true })
          })
      }}
      onKeyDown={(e) => {
        if (!e.currentTarget.contains(e.target as Node)) return
        const list = menuItems(e.currentTarget)
        const at = list.indexOf(document.activeElement as HTMLElement)
        const go = (index: number) => {
          e.preventDefault()
          list[(index + list.length) % list.length]?.focus()
        }
        if (e.key === 'ArrowDown') go(at + 1)
        else if (e.key === 'ArrowUp') go(at - 1)
        else if (e.key === 'Home') go(0)
        else if (e.key === 'End') go(list.length - 1)
        else if (e.key === 'Escape' || e.key === 'Tab') {
          e.preventDefault()
          dismiss()
        }
      }}
    >
      {/* Items such as Tags open a dialog: its trigger is a menu item like the rest */}
      <DialogTriggerRole.Provider value="menuitem">{children}</DialogTriggerRole.Provider>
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
 * Opens a cell's menu at the pointer on a right-click or a long press, except while its field is
 * being edited: that keeps the browser's own menu (paste) and text selection. From the keyboard
 * (Shift+F10, the Menu key) it opens under ⋯ (`anchorRef`), its first item focused. Events from the
 * cell's dialogs reach it through React's tree; they are not its own
 */
export const useContextMenuOpener = (
  menu: CellMenuState,
  fieldRef: RefObject<HTMLElement | null>,
  anchorRef: RefObject<HTMLElement | null>
) => {
  const wasEditing = useRef(false)
  const pressAt = useRef(-Infinity)
  const press = useRef<{
    x: number
    y: number
    timer: ReturnType<typeof setTimeout> | null
    opened: boolean
  } | null>(null)
  const stopTimer = () => {
    if (press.current?.timer) clearTimeout(press.current.timer)
    if (press.current) press.current.timer = null
  }
  useEffect(
    () => () => {
      if (press.current?.timer) clearTimeout(press.current.timer)
    },
    []
  )
  const openAtPress = () => {
    const current = press.current
    if (!current || current.opened) return
    stopTimer()
    current.opened = true
    menu.openAt(current.x, current.y)
  }
  const own = (e: React.SyntheticEvent) => e.currentTarget.contains(e.target as Node)

  return {
    onPointerDownCapture: (e: React.PointerEvent) => {
      if (!own(e)) return
      wasEditing.current = document.activeElement === fieldRef.current
      pressAt.current = Date.now()
      stopTimer()
      press.current = null
      if (e.pointerType !== 'touch' || wasEditing.current) return
      press.current = { x: e.clientX, y: e.clientY, opened: false, timer: null }
      press.current.timer = setTimeout(openAtPress, LONG_PRESS_MS)
    },
    onPointerMove: (e: React.PointerEvent) => {
      const current = press.current
      if (
        current?.timer &&
        Math.hypot(e.clientX - current.x, e.clientY - current.y) > LONG_PRESS_SLOP_PX
      )
        stopTimer()
    },
    // Lifted early, or the browser took the touch over to scroll
    onPointerUp: stopTimer,
    onPointerCancel: stopTimer,
    onTouchEnd: (e: React.TouchEvent) => {
      // The press opened the menu: no click follows, so the field doesn't take the focus (nor a
      // phone raise its keyboard)
      if (press.current?.opened) e.preventDefault()
    },
    onContextMenu: (e: React.MouseEvent) => {
      if (!own(e)) return
      if (press.current) {
        // A long press, which Android and Firefox also report: the cell's menu, not the browser's
        e.preventDefault()
        openAtPress()
        return
      }
      if (Date.now() - pressAt.current < POINTER_MENU_GAP_MS) {
        if (wasEditing.current || e.shiftKey) return
        e.preventDefault()
        menu.openAt(e.clientX, e.clientY)
        return
      }
      e.preventDefault()
      const focused = document.activeElement
      const from =
        focused instanceof HTMLElement && e.currentTarget.contains(focused)
          ? focused
          : fieldRef.current ?? (e.currentTarget as HTMLElement)
      const anchor = anchorRef.current
      menu.openFrom(anchor && anchor.getClientRects().length > 0 ? anchor : from, null, from)
    },
  }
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
