import React, { act, useRef } from 'react'
import { createRoot, Root } from 'react-dom/client'
import { FaCopy, FaEye, FaTrashAlt } from 'react-icons/fa'

import {
  CellMenu,
  CellMenuItem,
  LONG_PRESS_MS,
  useCellMenu,
  useContextMenuOpener,
} from '@/app/[team]/apps/[app]/_components/CellActions'
import GenericDialog from '@/components/common/GenericDialog'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const copy = jest.fn()

/** A cell: its field, its ⋯ button and its menu */
const Cell = () => {
  const menu = useCellMenu()
  const fieldRef = useRef<HTMLInputElement>(null)
  const moreRef = useRef<HTMLButtonElement>(null)
  const opener = useContextMenuOpener(menu, fieldRef, moreRef)
  return (
    <div data-cell {...opener}>
      <input ref={fieldRef} aria-label="Value" />
      <button ref={moreRef} type="button" onClick={() => menu.openFrom(moreRef.current!)}>
        More
      </button>
      <CellMenu menu={menu} label="Cell" anchorRef={moreRef}>
        <CellMenuItem icon={FaCopy} label="Copy" onClick={copy} />
        <CellMenuItem icon={FaEye} label="Reveal" onClick={() => {}} />
        <GenericDialog title="Tags" buttonVariant="menu" buttonContent="Tags">
          <GenericDialog title="New tag" buttonContent="New tag">
            Name and colour
          </GenericDialog>
        </GenericDialog>
        <CellMenuItem icon={FaTrashAlt} label="Delete" onClick={() => {}} danger />
      </CellMenu>
    </div>
  )
}

describe('a cell menu', () => {
  let container: HTMLDivElement
  let root: Root

  const cell = () => container.querySelector<HTMLElement>('[data-cell]')!
  const field = () => container.querySelector<HTMLInputElement>('input')!
  const menu = () => document.querySelector<HTMLElement>('[role="menu"]')
  const isOpen = () => Boolean(menu()) && !menu()!.classList.contains('hidden')
  const item = (label: string) =>
    Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]')).find(
      (button) => button.textContent === label
    )!

  // jsdom has no PointerEvent: a mouse event that says which kind of pointer it was
  const pointer = (type: string, pointerType: string, x = 10, y = 20) => {
    const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y })
    Object.defineProperty(event, 'pointerType', { value: pointerType })
    return event
  }
  const fire = (target: EventTarget, event: Event) =>
    act(async () => {
      target.dispatchEvent(event)
    })
  const contextMenu = (x = 10, y = 20) =>
    new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: x, clientY: y })
  const key = (target: EventTarget, name: string) =>
    fire(target, new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }))

  beforeEach(async () => {
    copy.mockClear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    await act(async () => root.render(<Cell />))
  })

  afterEach(async () => {
    jest.useRealTimers()
    await act(async () => root.unmount())
    container.remove()
  })

  describe('on a right-click', () => {
    it('opens at the pointer, in place of the browser’s menu', async () => {
      await fire(field(), pointer('pointerdown', 'mouse'))
      const event = contextMenu(40, 60)
      await fire(field(), event)
      expect(event.defaultPrevented).toBe(true)
      expect(isOpen()).toBe(true)
      expect(menu()!.style.left).toBe('40px')
    })

    it('leaves the browser’s menu to a field being edited, for pasting', async () => {
      field().focus()
      await fire(field(), pointer('pointerdown', 'mouse'))
      const event = contextMenu()
      await fire(field(), event)
      expect(event.defaultPrevented).toBe(false)
      expect(isOpen()).toBe(false)
    })
  })

  describe('with an item that opens a dialog', () => {
    const open = async () => {
      await fire(field(), pointer('pointerdown', 'mouse'))
      await fire(field(), contextMenu())
    }

    it('lists it as a menu item, like the rest', async () => {
      await open()
      expect(item('Tags')).toBeTruthy()
    })

    it('leaves the buttons in that dialog as they are', async () => {
      await open()
      await act(async () => item('Tags').click())
      const newTag = Array.from(
        document.querySelectorAll<HTMLElement>('[role="dialog"] button')
      ).find((button) => button.textContent === 'New tag')
      expect(newTag).toBeTruthy()
      expect(newTag!.getAttribute('role')).toBeNull()
    })
  })

  describe('from the keyboard', () => {
    const openFromKeyboard = async () => {
      field().focus()
      await fire(field(), contextMenu(0, 0))
    }

    it('opens with its first item focused', async () => {
      await openFromKeyboard()
      expect(isOpen()).toBe(true)
      expect(document.activeElement).toBe(item('Copy'))
    })

    it('moves through its items with the arrows, Home and End', async () => {
      await openFromKeyboard()
      await key(document.activeElement!, 'ArrowDown')
      expect(document.activeElement).toBe(item('Reveal'))
      await key(document.activeElement!, 'End')
      expect(document.activeElement).toBe(item('Delete'))
      await key(document.activeElement!, 'ArrowDown')
      expect(document.activeElement).toBe(item('Copy'))
      await key(document.activeElement!, 'ArrowUp')
      expect(document.activeElement).toBe(item('Delete'))
      await key(document.activeElement!, 'Home')
      expect(document.activeElement).toBe(item('Copy'))
    })

    it.each(['Escape', 'Tab'])(
      'closes on %s, handing the focus back to the field',
      async (name) => {
        await openFromKeyboard()
        await key(document.activeElement!, name)
        expect(isOpen()).toBe(false)
        expect(document.activeElement).toBe(field())
      }
    )

    it('hands the focus back once an item has done its work', async () => {
      jest.useFakeTimers()
      await openFromKeyboard()
      await act(async () => item('Copy').click())
      expect(copy).toHaveBeenCalled()
      await act(async () => {
        jest.runOnlyPendingTimers()
      })
      expect(isOpen()).toBe(false)
      expect(document.activeElement).toBe(field())
    })

    it('closes as the focus moves elsewhere', async () => {
      const elsewhere = document.createElement('button')
      document.body.appendChild(elsewhere)
      await openFromKeyboard()
      await act(async () => elsewhere.focus())
      expect(isOpen()).toBe(false)
      elsewhere.remove()
    })
  })

  describe('on a long press', () => {
    it('opens at the finger, and the press doesn’t go on to focus the field', async () => {
      jest.useFakeTimers()
      await fire(field(), pointer('pointerdown', 'touch', 30, 50))
      await act(async () => {
        jest.advanceTimersByTime(LONG_PRESS_MS)
      })
      expect(isOpen()).toBe(true)
      expect(menu()!.style.left).toBe('30px')

      const lift = new Event('touchend', { bubbles: true, cancelable: true })
      await fire(field(), lift)
      expect(lift.defaultPrevented).toBe(true)
    })

    it('is a swipe once the finger moves, and opens nothing', async () => {
      jest.useFakeTimers()
      await fire(field(), pointer('pointerdown', 'touch', 30, 50))
      await fire(field(), pointer('pointermove', 'touch', 30, 80))
      await act(async () => {
        jest.advanceTimersByTime(LONG_PRESS_MS * 2)
      })
      expect(isOpen()).toBe(false)
    })

    it('opens nothing when the finger lifts first: that is a tap', async () => {
      jest.useFakeTimers()
      await fire(field(), pointer('pointerdown', 'touch'))
      await fire(field(), pointer('pointerup', 'touch'))
      await act(async () => {
        jest.advanceTimersByTime(LONG_PRESS_MS * 2)
      })
      expect(isOpen()).toBe(false)
      const lift = new Event('touchend', { bubbles: true, cancelable: true })
      await fire(field(), lift)
      expect(lift.defaultPrevented).toBe(false)
    })

    it('takes over the browser’s own long-press menu', async () => {
      await fire(field(), pointer('pointerdown', 'touch', 30, 50))
      const event = contextMenu(30, 50)
      await fire(field(), event)
      expect(event.defaultPrevented).toBe(true)
      expect(isOpen()).toBe(true)
    })
  })
})
