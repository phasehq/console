import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { ApiSecretTypeChoices } from '@/apollo/graphql'
import { TypeSelector } from '@/components/environments/secrets/TypeSelector'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

// jsdom lays nothing out: the control is 3 segments of 50px from x=100, or nothing while hidden
let shown = true
const observers = new Set<ResizeObserverCallback>()

class FakeResizeObserver {
  constructor(private callback: ResizeObserverCallback) {}
  observe() {
    observers.add(this.callback)
  }
  unobserve() {}
  disconnect() {
    observers.delete(this.callback)
  }
}

const rect = (left: number, width: number) =>
  ({ left, width, top: 0, height: shown ? 20 : 0, right: left + width, bottom: 20 }) as DOMRect

describe('TypeSelector', () => {
  let container: HTMLDivElement
  let root: Root
  const originalObserver = globalThis.ResizeObserver
  const originalRect = HTMLElement.prototype.getBoundingClientRect

  beforeAll(() => {
    globalThis.ResizeObserver = FakeResizeObserver as unknown as typeof ResizeObserver
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      if (!shown) return rect(0, 0)
      if (this.tagName === 'BUTTON') {
        const index = [...this.parentElement!.querySelectorAll('button')].indexOf(
          this as HTMLButtonElement
        )
        return rect(102 + index * 50, 48)
      }
      return rect(100, 152)
    }
  })

  afterAll(() => {
    globalThis.ResizeObserver = originalObserver
    HTMLElement.prototype.getBoundingClientRect = originalRect
  })

  beforeEach(() => {
    shown = true
    observers.clear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  const render = (type: ApiSecretTypeChoices) =>
    act(async () => root.render(<TypeSelector currentType={type} onChange={() => {}} labelled />))
  const pill = () => container.querySelector<HTMLDivElement>('div > div.absolute')!
  // The control is shown or hidden, as a menu opening or closing does
  const show = (value: boolean) =>
    act(async () => {
      shown = value
      observers.forEach((callback) => callback([], {} as ResizeObserver))
    })

  it('sits on the type in use from the start', async () => {
    await render(ApiSecretTypeChoices.Secret)
    expect(pill().style.left).toBe('52px')
    expect(pill().style.width).toBe('48px')
  })

  it('slides over when another type is picked in view', async () => {
    await render(ApiSecretTypeChoices.Secret)
    await render(ApiSecretTypeChoices.Config)
    expect(pill().style.left).toBe('2px')
    expect(pill().className).toContain('transition-all')
  })

  it('stays on its type while hidden, rather than going to the left edge', async () => {
    await render(ApiSecretTypeChoices.Secret)
    await show(false)
    expect(pill().style.left).toBe('52px')
    await show(true)
    expect(pill().style.left).toBe('52px')
  })

  it('shown again after the type changed out of sight, is in place without sliding', async () => {
    await render(ApiSecretTypeChoices.Secret)
    await show(false)
    await render(ApiSecretTypeChoices.Sealed)
    await show(true)
    expect(pill().style.left).toBe('102px')
    expect(pill().className).not.toContain('transition-all')
  })
})
