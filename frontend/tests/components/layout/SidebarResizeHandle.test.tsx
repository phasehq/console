import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { SidebarResizeHandle } from '@/components/layout/SidebarResizeHandle'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('SidebarResizeHandle', () => {
  let container: HTMLDivElement
  let root: Root
  let setCollapsed: jest.Mock
  let props: { collapsed: boolean; animating: boolean }

  // The sidebar, as the handle sees it: a parent with a width, told to collapse or expand
  const render = async (next: Partial<typeof props> = {}) => {
    props = { ...props, ...next }
    await act(async () => {
      root.render(
        <aside>
          <SidebarResizeHandle {...props} setCollapsed={setCollapsed} />
        </aside>
      )
    })
  }

  const sidebar = () => container.querySelector('aside') as HTMLElement
  const handle = () => container.querySelector('[role="separator"]') as HTMLElement
  const variable = () => sidebar().style.getPropertyValue('--sidebar-width')
  const saved = () => localStorage.getItem('sidebar-width')

  // jsdom has no layout, so the sidebar's width is given
  const startDrag = async (clientX: number, sidebarWidth: number) => {
    jest
      .spyOn(sidebar(), 'getBoundingClientRect')
      .mockReturnValue({ width: sidebarWidth } as DOMRect)
    await pointer('pointerdown', clientX)
  }

  const pointer = (type: string, clientX: number) =>
    act(async () => {
      handle().dispatchEvent(new MouseEvent(type, { bubbles: true, clientX, button: 0 }))
    })

  const press = (key: string) =>
    act(async () => {
      handle().dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key }))
    })

  beforeEach(async () => {
    localStorage.clear()
    // jsdom does not implement pointer capture
    Element.prototype.setPointerCapture = jest.fn()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    setCollapsed = jest.fn()
    props = { collapsed: false, animating: false }
    await render()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('follows the pointer and saves the width it is let go at', async () => {
    await startDrag(256, 256)
    await pointer('pointermove', 300)
    expect(variable()).toBe('300px')

    await pointer('pointerup', 310)
    expect(variable()).toBe('310px')
    expect(saved()).toBe('310')
    expect(handle().getAttribute('aria-valuenow')).toBe('310')
    expect(setCollapsed).not.toHaveBeenCalled()
  })

  it('stays at its narrowest until the pointer is past the threshold, then collapses', async () => {
    await startDrag(256, 256)
    await pointer('pointermove', 128)
    expect(variable()).toBe('208px')
    expect(setCollapsed).not.toHaveBeenCalled()

    await pointer('pointermove', 127)
    expect(setCollapsed).toHaveBeenCalledTimes(1)
    expect(setCollapsed).toHaveBeenCalledWith(true)
  })

  it('keeps the width from before a drag that collapsed it', async () => {
    await startDrag(256, 256)
    await pointer('pointermove', 100)
    await render({ collapsed: true, animating: true })
    await pointer('pointerup', 100)
    await render({ animating: false })

    expect(saved()).toBeNull()
    expect(handle().getAttribute('aria-valuenow')).toBe('64')

    // Expanded again, by the toggle
    await render({ collapsed: false })
    expect(variable()).toBe('256px')
  })

  it('opens the rail once it is dragged out past the threshold, then follows the pointer', async () => {
    await render({ collapsed: true })
    await startDrag(64, 64)
    await pointer('pointermove', 144)
    expect(setCollapsed).not.toHaveBeenCalled()

    await pointer('pointermove', 145)
    expect(setCollapsed).toHaveBeenCalledWith(false)
    expect(variable()).toBe('208px')

    // Still opening: the width the animation ends at moves with the pointer
    await render({ collapsed: false, animating: true })
    await pointer('pointermove', 300)
    expect(variable()).toBe('300px')

    await render({ animating: false })
    await pointer('pointerup', 300)
    expect(saved()).toBe('300')
    expect(setCollapsed).toHaveBeenCalledTimes(1)
  })

  it('changes one at a time: a change asked for mid-animation waits for it to end', async () => {
    await startDrag(256, 256)
    await pointer('pointermove', 100)
    await render({ collapsed: true, animating: true })
    setCollapsed.mockClear()

    // Pulled back out while it is still closing
    await pointer('pointermove', 250)
    expect(setCollapsed).not.toHaveBeenCalled()

    await render({ animating: false })
    expect(setCollapsed).toHaveBeenCalledWith(false)
    expect(variable()).toBe('250px')
  })

  it('ends a drag let go mid-animation where the pointer was', async () => {
    await startDrag(256, 256)
    await pointer('pointermove', 100)
    await render({ collapsed: true, animating: true })
    setCollapsed.mockClear()

    await pointer('pointermove', 250)
    await pointer('pointerup', 250)
    expect(saved()).toBeNull()

    await render({ animating: false })
    expect(setCollapsed).toHaveBeenCalledWith(false)
    expect(saved()).toBe('250')
  })

  it('collapses and expands with the arrow keys', async () => {
    await press('Home')
    expect(saved()).toBe('208')
    expect(setCollapsed).not.toHaveBeenCalled()

    await press('ArrowLeft')
    expect(setCollapsed).toHaveBeenLastCalledWith(true)

    await render({ collapsed: true })
    await press('ArrowLeft')
    await press('End')
    expect(setCollapsed).toHaveBeenCalledTimes(1)
    expect(saved()).toBe('208')

    await press('ArrowRight')
    expect(setCollapsed).toHaveBeenLastCalledWith(false)
  })

  it('ignores a double click on the rail', async () => {
    await render({ collapsed: true })
    await act(async () => {
      handle().dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
    })

    expect(saved()).toBeNull()
    expect(setCollapsed).not.toHaveBeenCalled()
  })
})
