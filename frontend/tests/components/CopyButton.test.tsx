import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'
import { FaCopy } from 'react-icons/fa'

import CopyButton from '@/components/common/CopyButton'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('CopyButton', () => {
  let container: HTMLDivElement
  let root: Root
  const writeText = jest.fn(() => Promise.resolve())

  beforeAll(() => {
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
  })

  beforeEach(() => {
    jest.useFakeTimers()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    writeText.mockClear()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.useRealTimers()
  })

  const click = () => act(async () => container.querySelector('button')!.click())
  const copiedLabel = () =>
    [...container.querySelectorAll('span')].find((span) => span.textContent === 'Copied!')

  it('says "Copied!" in place of its content', async () => {
    await act(async () => root.render(<CopyButton value="s3cr3t" />))
    expect(copiedLabel()!.getAttribute('aria-hidden')).toBe('true')
    await click()
    expect(writeText).toHaveBeenCalledWith('s3cr3t')
    expect(copiedLabel()!.getAttribute('aria-hidden')).toBe('false')
  })

  it('turns an icon green for a moment instead, as it has no room for the word', async () => {
    const onCopy = jest.fn()
    await act(async () =>
      root.render(
        <CopyButton value="s3cr3t" feedback="color" onCopy={onCopy}>
          <FaCopy data-testid="icon" />
        </CopyButton>
      )
    )
    const content = () => container.querySelector('[data-testid="icon"]')!.parentElement!
    expect(copiedLabel()).toBeUndefined()
    expect(content().className).not.toContain('text-emerald')

    await click()
    expect(onCopy).toHaveBeenCalledTimes(1)
    expect(copiedLabel()).toBeUndefined()
    expect(content().className).toContain('text-emerald')
    expect(content().getAttribute('aria-hidden')).toBe('false')

    await act(async () => jest.advanceTimersByTime(1000))
    expect(content().className).not.toContain('text-emerald')
  })
})
