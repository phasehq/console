import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'
import { MissingCell } from '@/app/[team]/apps/[app]/_components/MissingCell'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('MissingCell', () => {
  let container: HTMLDivElement
  let root: Root
  const onAction = jest.fn()

  const button = () => container.querySelector('button')!
  // The offer is a button-like pill in the cell, in place of its ring
  const offered = () => !container.querySelector('[aria-hidden]')
  // jsdom has no PointerEvent: a mouse event that says which kind of pointer it was
  const pressDown = (target: EventTarget, pointerType: string) =>
    act(async () => {
      const event = new MouseEvent('pointerdown', { bubbles: true, cancelable: true })
      Object.defineProperty(event, 'pointerType', { value: pointerType })
      target.dispatchEvent(event)
    })
  const press = async (pointerType: string) => {
    await pressDown(button(), pointerType)
    await act(async () => button().click())
  }

  beforeEach(async () => {
    onAction.mockClear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    await act(async () => root.render(<MissingCell actionLabel="Add value" onAction={onAction} />))
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('takes its action on a click', async () => {
    await press('mouse')
    expect(onAction).toHaveBeenCalledTimes(1)
  })

  it('takes its action from the keyboard', async () => {
    await act(async () => button().click())
    expect(onAction).toHaveBeenCalledTimes(1)
  })

  it('offers its action on a first tap, and takes it on a second', async () => {
    await press('touch')
    expect(onAction).not.toHaveBeenCalled()
    expect(offered()).toBe(true)
    await press('touch')
    expect(onAction).toHaveBeenCalledTimes(1)
    expect(offered()).toBe(false)
  })

  it('withdraws the offer on a tap elsewhere', async () => {
    await press('touch')
    await pressDown(document.body, 'touch')
    expect(offered()).toBe(false)
    await press('touch')
    expect(onAction).not.toHaveBeenCalled()
  })
})
