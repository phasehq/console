'use client'

import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import clsx from 'clsx'

const RAIL_WIDTH = 64
const MIN_WIDTH = 208
const MAX_WIDTH = 448
const DEFAULT_WIDTH = 256
// Dragged narrower than COLLAPSE_AT the sidebar collapses, and the rail dragged wider than EXPAND_AT
// expands. Both are about halfway between the two; the gap stops a pointer at rest from flipping it
const COLLAPSE_AT = 128
const EXPAND_AT = 144
const KEYBOARD_STEP = 16
const WIDTH_KEY = 'sidebar-width'

export const SIDEBAR_WIDTH = `var(--sidebar-width, ${DEFAULT_WIDTH}px)`

const clamp = (width: number) => Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(width)))

type SidebarResizeHandleProps = {
  collapsed: boolean
  // True while the sidebar moves between collapsed and expanded
  animating: boolean
  setCollapsed: (collapsed: boolean) => void
}

// Resizes its parent, and collapses or expands it when dragged far enough. The width lives in a CSS
// variable there, so dragging never re-renders the sidebar
export const SidebarResizeHandle = ({
  collapsed,
  animating,
  setCollapsed,
}: SidebarResizeHandleProps) => {
  const handleRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(DEFAULT_WIDTH)
  const [dragging, setDragging] = useState(false)
  // Where the drag began, the sidebar's width then, where the pointer is now, and whether it has let go
  const drag = useRef<{ startX: number; startWidth: number; x: number; released?: boolean } | null>(
    null
  )

  const apply = useCallback(
    (next: number) =>
      handleRef.current?.parentElement?.style.setProperty('--sidebar-width', `${next}px`),
    []
  )

  const commit = useCallback(
    (next: number) => {
      const clamped = clamp(next)
      apply(clamped)
      setWidth(clamped)
      try {
        localStorage.setItem(WIDTH_KEY, String(clamped))
      } catch {
        // Storage can be blocked; the width then resets when the page reloads
      }
    },
    [apply]
  )

  // A layout effect, so a saved width is applied before the first paint
  useLayoutEffect(() => {
    let stored = NaN
    try {
      stored = Number(localStorage.getItem(WIDTH_KEY))
    } catch {
      // Storage can be blocked
    }
    if (stored) setWidth(clamp(stored))
  }, [])

  // The variable holds the saved width, except while a drag moves it. So a sidebar that a drag
  // collapsed expands again at the width it had before that drag
  useLayoutEffect(() => {
    if (!drag.current) apply(width)
  }, [apply, collapsed, width])

  const draggedWidth = () =>
    drag.current ? drag.current.startWidth + drag.current.x - drag.current.startX : width

  // Puts the sidebar where the pointer asks for it, and returns whether that leaves it collapsed
  const follow = () => {
    const wanted = draggedWidth()
    const wantsCollapsed = collapsed ? wanted <= EXPAND_AT : wanted < COLLAPSE_AT
    // One change at a time: one asked for while it animates waits for the effect below to ask again
    const changes = !animating && wantsCollapsed !== collapsed
    if (!wantsCollapsed) apply(clamp(wanted))
    if (changes) setCollapsed(wantsCollapsed)
    return collapsed !== changes
  }

  const finishDrag = () => {
    if (!follow()) commit(draggedWidth())
    drag.current = null
  }

  const followOnceSettled = useEffectEvent(() => {
    if (drag.current?.released) finishDrag()
    else if (drag.current) follow()
  })

  useEffect(() => {
    if (!animating) followOnceSettled()
  }, [animating])

  const endDrag = () => {
    if (!drag.current) return
    setDragging(false)
    // Let go while it animates: the effect above finishes the drag where the pointer was
    if (animating) drag.current.released = true
    else finishDrag()
  }

  const handleKeyDown = (event: React.KeyboardEvent) => {
    // One step narrower than the narrowest collapses it, and one step wider opens the rail
    if (collapsed ? event.key === 'ArrowRight' : event.key === 'ArrowLeft' && width === MIN_WIDTH) {
      event.preventDefault()
      if (!animating) setCollapsed(!collapsed)
      return
    }
    if (collapsed) return

    const next = {
      ArrowLeft: width - KEYBOARD_STEP,
      ArrowRight: width + KEYBOARD_STEP,
      Home: MIN_WIDTH,
      End: MAX_WIDTH,
    }[event.key]
    if (next === undefined) return
    event.preventDefault()
    commit(next)
  }

  return (
    <div
      ref={handleRef}
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuemin={RAIL_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-valuenow={collapsed ? RAIL_WIDTH : width}
      tabIndex={0}
      onPointerDown={(event) => {
        if (event.button !== 0) return
        // Stops the drag from selecting text
        event.preventDefault()
        event.currentTarget.setPointerCapture(event.pointerId)
        drag.current = {
          startX: event.clientX,
          startWidth: event.currentTarget.parentElement?.getBoundingClientRect().width ?? width,
          x: event.clientX,
        }
        setDragging(true)
      }}
      onPointerMove={(event) => {
        if (!drag.current || drag.current.released) return
        drag.current.x = event.clientX
        follow()
      }}
      onPointerUp={(event) => {
        if (drag.current && !drag.current.released) drag.current.x = event.clientX
        endDrag()
      }}
      onPointerCancel={endDrag}
      onLostPointerCapture={endDrag}
      onDoubleClick={() => !collapsed && commit(DEFAULT_WIDTH)}
      onKeyDown={handleKeyDown}
      className="group/resize absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize touch-none outline-none"
    >
      <div
        className={clsx(
          'absolute inset-y-0 left-1 w-px transition-colors',
          dragging
            ? 'bg-emerald-500'
            : 'group-hover/resize:bg-neutral-500/60 group-focus-visible/resize:bg-emerald-500'
        )}
      />
    </div>
  )
}
