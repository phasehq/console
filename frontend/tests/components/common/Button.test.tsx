import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { Button } from '@/components/common/Button'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('Button', () => {
  test('textWarning is the text link in amber', async () => {
    const container = document.createElement('div')
    const root = createRoot(container)
    await act(async () =>
      root.render(
        <>
          <Button variant="text">Emerald</Button>
          <Button variant="textWarning">Amber</Button>
        </>
      )
    )

    const [text, warning] = Array.from(container.querySelectorAll('button'))
    expect(text.className).toContain('text-emerald-500')
    expect(warning.className).toContain('text-amber-700')
    expect(warning.className).toContain('dark:text-amber-400')
    // Like the emerald link: no pill and no padding.
    expect(warning.className).not.toMatch(/rounded-full|px-3/)

    await act(async () => root.unmount())
  })

  test('a loading button is disabled whatever the caller passes', async () => {
    const container = document.createElement('div')
    const root = createRoot(container)
    const submitted = jest.fn((event: React.FormEvent) => event.preventDefault())
    const render = (isLoading: boolean) =>
      act(async () =>
        root.render(
          <form onSubmit={submitted}>
            <input name="name" defaultValue="x" />
            <Button type="submit" isLoading={isLoading} disabled={false}>
              Save
            </Button>
          </form>
        )
      )

    await render(false)
    expect(container.querySelector('button')!.disabled).toBe(false)

    // A form whose default button is disabled is not sent by Enter in a field.
    await render(true)
    expect(container.querySelector('button')!.disabled).toBe(true)

    await act(async () => root.unmount())
  })
})
