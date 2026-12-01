import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { EnvTabStrip } from '@/app/[team]/apps/[app]/_components/EnvTabs'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = (id: string, name: string) => ({ id, name, color: null }) as never
const ENVS = [
  env('dev', 'Development'),
  env('staging', 'Staging'),
  env('prod', 'Production'),
  env('qa', 'QA'),
]

describe('EnvTabStrip', () => {
  let container: HTMLDivElement
  let root: Root
  const onShowOnly = jest.fn()
  const onToggle = jest.fn()
  const onRestore = jest.fn()
  const onShowAll = jest.fn()

  // jsdom lays nothing out: every tab is 100px wide, in a strip `room` wide
  const render = (activeId: string, room: number) => {
    jest.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(100)
    jest.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(room)
    return act(async () =>
      root.render(
        <EnvTabStrip
          environments={ENVS}
          activeId={activeId}
          restoreTitle="Show all environments"
          onRestore={onRestore}
          activeTools={<button type="button">Options</button>}
          onShowOnly={onShowOnly}
          onToggle={onToggle}
          onShowAll={onShowAll}
        />
      )
    )
  }
  // The strip's own tabs, not its hidden copy that measures them
  const tabNames = () =>
    [...container.querySelectorAll<HTMLElement>('[aria-current], button[title*=" · Shift-click"]')]
      .filter((tab) => !tab.closest('[inert]'))
      .map((tab) => tab.textContent)
  const more = () =>
    [...container.querySelectorAll('button')].find((button) => button.textContent?.includes('more'))

  beforeAll(() => {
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
    onShowOnly.mockClear()
    onToggle.mockClear()
    onRestore.mockClear()
    onShowAll.mockClear()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.restoreAllMocks()
  })

  it('shows every env as a tab when they fit', async () => {
    await render('staging', 400)
    expect(tabNames()).toEqual(['Development', 'Staging', 'Production', 'QA'])
    expect(more()).toBeUndefined()
  })

  it("goes back to the envs shown before from the open tab's name, which carries its tools", async () => {
    await render('staging', 400)
    const open = container.querySelector<HTMLButtonElement>('[aria-current]')!
    expect(open.title).toBe('Show all environments')
    expect(open.parentElement!.textContent).toContain('Options')
    await act(async () => open.click())
    expect(onRestore).toHaveBeenCalledTimes(1)
    expect(onShowOnly).not.toHaveBeenCalled()
  })

  it('folds those past the width into "+N more", in order', async () => {
    // Room for two tabs beside "+N more"
    await render('dev', 300)
    expect(tabNames()).toEqual(['Development', 'Staging'])
    expect(more()!.textContent).toBe('+2 more')
  })

  it('keeps the open tab in view, in place of the last one that fit', async () => {
    await render('qa', 300)
    expect(tabNames()).toEqual(['Development', 'QA'])
    expect(more()!.textContent).toBe('+2 more')
  })

  it('shows a folded env alongside the open one, or every env, from "+N more"', async () => {
    await render('qa', 300)
    await act(async () => more()!.click())
    const folded = [...document.querySelectorAll<HTMLButtonElement>('button')].filter(
      (button) =>
        button.title.endsWith(' alongside') && button.closest('[id^="headlessui-popover-panel"]')
    )
    expect(folded.map((button) => button.textContent)).toEqual(['Staging', 'Production'])
    await act(async () => folded.find((button) => button.textContent === 'Production')!.click())
    expect(onToggle).toHaveBeenCalledWith('prod')
    expect(onShowOnly).not.toHaveBeenCalled()

    await act(async () => more()!.click())
    const showAll = [...document.querySelectorAll<HTMLButtonElement>('button')].find(
      (button) => button.textContent === 'Show all environments'
    )!
    await act(async () => showAll.click())
    expect(onShowAll).toHaveBeenCalledTimes(1)
  })
})
