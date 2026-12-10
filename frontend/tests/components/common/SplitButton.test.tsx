import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { SplitButton } from '@/components/common/SplitButton'
import { translatePage } from '@/tests/helpers/pageTranslation'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('SplitButton', () => {
  let container: HTMLDivElement
  let root: Root

  const render = async (isLoading: boolean, arrow?: 'left' | 'right') => {
    await act(async () =>
      root.render(
        <SplitButton variant="primary" menuContent={null} isLoading={isLoading} arrow={arrow}>
          Save
        </SplitButton>
      )
    )
  }
  const button = () => container.querySelector('button')!
  const spinners = () => button().querySelectorAll('[role="status"]').length

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  // Translation replaces the label's text node, which nothing can then be inserted before
  it.each([undefined, 'left', 'right'] as const)(
    'starts and stops loading on a translated page, with arrow %s',
    async (arrow) => {
      await render(false, arrow)
      translatePage(container)

      await render(true, arrow)
      expect(spinners()).toBe(1)
      expect(button().disabled).toBe(true)

      translatePage(container)
      await render(false, arrow)
      expect(spinners()).toBe(0)
      expect(button().textContent).toBe('[Save]')
    }
  )
})
