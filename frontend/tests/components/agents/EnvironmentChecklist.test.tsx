import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { EnvironmentChecklist, productionTicked } from '@/components/agents/EnvironmentChecklist'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const environments = [
  { id: 'dev', name: 'Development', envType: 'DEV' },
  { id: 'staging', name: 'Staging', envType: 'STAGING' },
  { id: 'prod', name: 'Production', envType: 'PROD' },
]

describe('EnvironmentChecklist', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  const render = async (selected: string[], onChange = jest.fn()) => {
    await act(async () =>
      root.render(
        <EnvironmentChecklist
          id="envs"
          label="Environments"
          environments={environments}
          selected={selected}
          onChange={onChange}
        />
      )
    )
    return onChange
  }
  const box = (name: string) =>
    Array.from(container.querySelectorAll<HTMLButtonElement>('[role="checkbox"]')).find((b) =>
      b.textContent?.includes(name)
    )!
  const warning = () => container.querySelector('[role="alert"], .text-amber-500, [class*="amber"]')

  test('warns, without blocking, when Production is ticked', async () => {
    const onChange = await render(['dev'])
    expect(container.textContent).not.toContain('production environment')

    await act(async () => box('Production').click())
    // The parent decides; the warning follows the selection it is given.
    expect(onChange).toHaveBeenCalledWith(['dev', 'prod'])
    await render(['dev', 'prod'], onChange)
    expect(container.textContent).toContain(
      'The Agent has requested access to your production environment. Please review this request carefully.'
    )
    // Nothing is disabled: the person can still go ahead.
    expect(box('Production').getAttribute('aria-disabled')).not.toBe('true')
    expect(box('Production').disabled).toBe(false)

    await render(['dev'], onChange)
    expect(container.textContent).not.toContain('production environment')
  })

  test('the type is read whatever its case, and a missing type never warns', () => {
    expect(productionTicked([{ id: 'p', name: 'Live', envType: 'prod' }], ['p'])).toBe(true)
    expect(productionTicked([{ id: 'p', name: 'Live', envType: 'PROD' }], ['p'])).toBe(true)
    expect(productionTicked([{ id: 'p', name: 'Production' }], ['p'])).toBe(false)
    expect(productionTicked(environments, ['dev', 'staging'])).toBe(false)
    expect(productionTicked(environments, [])).toBe(false)
  })
})
