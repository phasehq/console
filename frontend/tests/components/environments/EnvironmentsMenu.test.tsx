import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { EnvironmentsMenu } from '@/app/[team]/apps/[app]/_components/EnvironmentsMenu'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = (id: string, name: string) => ({ id, name, color: null }) as never
const ENVS = [env('dev', 'Development'), env('staging', 'Staging'), env('prod', 'Production')]

describe('EnvironmentsMenu', () => {
  let container: HTMLDivElement
  let root: Root
  const onToggle = jest.fn()
  const onSolo = jest.fn()

  const render = (shown: string[], dirty: string[] = []) =>
    act(async () =>
      root.render(
        <EnvironmentsMenu
          title="Environments"
          environments={ENVS}
          checkedEnvIds={new Set(shown)}
          dirtyEnvIds={new Set(dirty)}
          onToggle={onToggle}
          onSolo={onSolo}
          onShowAll={() => {}}
        />
      )
    )
  const open = () =>
    act(async () => container.querySelector<HTMLButtonElement>('h1 > button')!.click())
  const name = (label: string) =>
    [...document.querySelectorAll<HTMLButtonElement>('li button')].find(
      (button) => button.textContent === label
    )!
  const toggle = (label: string) =>
    name(label).closest('li')!.querySelector<HTMLButtonElement>('[role="switch"]')!

  beforeAll(() => {
    // The panel's anchoring watches its size; jsdom has no ResizeObserver
    globalThis.ResizeObserver ??= class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver
  })

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    onToggle.mockClear()
    onSolo.mockClear()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('shows only an env from its name, and closes', async () => {
    await render(['dev', 'staging', 'prod'])
    await open()
    await act(async () => name('Staging').click())
    expect(onSolo).toHaveBeenCalledWith('staging')
    expect(onToggle).not.toHaveBeenCalled()
    // The panel is on its way out (jsdom never ends its transition)
    expect(container.querySelector('h1 > button')!.getAttribute('aria-expanded')).toBe('false')
  })

  it('shows or hides an env from its switch, staying open for the next', async () => {
    await render(['dev'])
    await open()
    expect(toggle('Production').getAttribute('aria-checked')).toBe('false')
    await act(async () => toggle('Production').click())
    expect(onToggle).toHaveBeenCalledWith('prod')
    expect(onSolo).not.toHaveBeenCalled()
    expect(container.querySelector('h1 > button')!.getAttribute('aria-expanded')).toBe('true')
  })

  it('keeps the only env shown, and one with undeployed changes, from being hidden', async () => {
    await render(['dev'])
    await open()
    expect(
      toggle('Development').getAttribute('aria-disabled') ?? toggle('Development').disabled
    ).toBeTruthy()
    expect(toggle('Development').closest('[title]')!.getAttribute('title')).toBe(
      'At least one environment stays shown'
    )
    // Already the only one: its name just closes the menu
    await act(async () => name('Development').click())
    expect(onSolo).not.toHaveBeenCalled()

    await render(['dev', 'staging'], ['staging'])
    await open()
    expect(toggle('Staging').closest('[title]')!.getAttribute('title')).toBe(
      'Deploy or discard the changes in Staging before hiding it'
    )
    await act(async () => toggle('Staging').click())
    expect(onToggle).not.toHaveBeenCalled()
  })
})
