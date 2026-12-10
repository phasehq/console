import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

// The header's dialogs and syncs menu bring their own queries; the columns under test need none
jest.mock('@/components/environments/CreateEnvironmentDialog', () => ({
  CreateEnvironmentDialog: () => null,
}))
jest.mock('@/components/environments/ManageEnvironmentDialog', () => ({
  ManageEnvironmentDialog: () => null,
}))
jest.mock('@/components/syncing/EnvSyncsMenu', () => ({ EnvSyncsMenu: () => null }))

import { SecretsGridHeader } from '@/app/[team]/apps/[app]/_components/SecretsGridHeader'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = (id: string, name: string) => ({ id, name, color: null }) as never
const ENVS = [env('env-1', 'Development'), env('env-2', 'Staging'), env('env-3', 'Production')]
// Hidden envs have no column
const columns = (...shown: string[]) =>
  ENVS.filter((environment: { id: string }) => shown.includes(environment.id)).map(
    (environment) => ({ env: environment, checked: true, pending: false })
  ) as never

describe('SecretsGridHeader column resizing', () => {
  let container: HTMLDivElement
  let root: Root
  const onResize = jest.fn()
  const onResizePreview = jest.fn()

  const render = (shown: string[]) =>
    act(async () => {
      root.render(
        <table>
          <SecretsGridHeader
            columns={columns(...shown)}
            appId="app-1"
            canCreateEnvironments={false}
            allowReordering
            dirtyEnvIds={new Set()}
            envCount={3}
            restoreCount={2}
            environments={ENVS as never}
            onToggle={() => {}}
            onSolo={() => {}}
            onShowAll={() => {}}
            onMove={() => {}}
            onDrop={() => {}}
            onExport={() => {}}
            revealedEnvIds={new Set()}
            onToggleReveal={() => {}}
            keyColumnId="key:app-1"
            onResizePreview={onResizePreview}
            onResize={onResize}
            newEnvironmentRef={{ current: null }}
            envContents={() => null}
          />
        </table>
      )
    })
  const handle = (name: string) =>
    container.querySelector<HTMLElement>(`[role="separator"][aria-label="Resize ${name}"]`)
  const pointer = (target: HTMLElement, type: string, clientX: number) =>
    act(async () => {
      target.dispatchEvent(new MouseEvent(type, { bubbles: true, button: 0, clientX }))
    })

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    onResize.mockClear()
    onResizePreview.mockClear()
    // jsdom lays nothing out and has no pointer capture: every header is 300px wide here
    jest
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({ width: 300 } as DOMRect)
    HTMLElement.prototype.setPointerCapture = jest.fn()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.restoreAllMocks()
  })

  it('gives an env shown on its own a handle, saving under an id of its own', async () => {
    await render(['env-2'])
    expect(handle('Staging')).not.toBeNull()

    await act(async () => {
      handle('Staging')!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })
      )
    })
    expect(onResize).toHaveBeenLastCalledWith('solo:env-2', 316)

    await act(async () => {
      handle('Staging')!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
    })
    expect(onResize).toHaveBeenLastCalledWith('solo:env-2', null)
  })

  it("saves under the env's own id among other envs", async () => {
    await render(['env-1', 'env-2'])
    await act(async () => {
      handle('Staging')!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'ArrowLeft', shiftKey: true, bubbles: true })
      )
    })
    expect(onResize).toHaveBeenLastCalledWith('env-2', 236)
  })

  it('saves a drag when the pointer is released, and undoes one that ends where it began', async () => {
    await render(['env-2'])
    const staging = handle('Staging')!

    await pointer(staging, 'pointerdown', 500)
    await pointer(staging, 'pointermove', 420)
    await pointer(staging, 'pointerup', 420)
    expect(onResize).toHaveBeenCalledTimes(1)
    expect(onResize).toHaveBeenLastCalledWith('solo:env-2', 220)

    onResize.mockClear()
    await pointer(staging, 'pointerdown', 500)
    await pointer(staging, 'pointermove', 440)
    await pointer(staging, 'pointermove', 500)
    await pointer(staging, 'pointerup', 500)
    expect(onResize).not.toHaveBeenCalled()
    // The widths the drag put on the table go back to the saved ones
    expect(onResizePreview).toHaveBeenLastCalledWith('solo:env-2', null)
  })
})

describe('SecretsGridHeader columns scheduled for deletion', () => {
  let container: HTMLDivElement
  let root: Root
  const onOpenDeleted = jest.fn()
  const onToggle = jest.fn()
  const onSolo = jest.fn()

  const deleted = (canRestore: boolean) => ({
    id: 'env-2',
    name: 'Staging',
    envType: 'STAGING',
    index: 1,
    deletedAt: '2026-11-22T12:00:00Z',
    deletionScheduledFor: '2026-11-23T12:00:00Z',
    deletionDelayed: false,
    canRestore,
  })
  const render = (canRestore: boolean) =>
    act(async () => {
      root.render(
        <table>
          <SecretsGridHeader
            columns={
              [
                { env: env('env-1', 'Development'), checked: true, pending: false },
                {
                  env: env('env-2', 'Staging'),
                  checked: false,
                  pending: false,
                  deleted: deleted(canRestore),
                },
                { env: env('env-3', 'Production'), checked: true, pending: false },
              ] as never
            }
            appId="app-1"
            canCreateEnvironments={false}
            allowReordering
            dirtyEnvIds={new Set()}
            envCount={2}
            restoreCount={0}
            environments={[env('env-1', 'Development'), env('env-3', 'Production')]}
            onToggle={onToggle}
            onSolo={onSolo}
            onShowAll={() => {}}
            onMove={() => {}}
            onDrop={() => {}}
            onExport={() => {}}
            revealedEnvIds={new Set()}
            onToggleReveal={() => {}}
            keyColumnId="key:app-1"
            onResizePreview={() => {}}
            onResize={() => {}}
            newEnvironmentRef={{ current: null }}
            envContents={() => null}
            onOpenDeleted={onOpenDeleted}
          />
        </table>
      )
    })
  const header = () => container.querySelector<HTMLElement>('th[data-deleted]')!

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    onOpenDeleted.mockClear()
    onToggle.mockClear()
    onSolo.mockClear()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('stands between its neighbours with a clock, and opens the environment when clicked', async () => {
    await render(true)
    const headers = Array.from(container.querySelectorAll('th[data-env-column]'))
    expect(headers.indexOf(header())).toBe(1)
    expect(header().dataset.deleted).toBe('scheduled')

    const button = header().querySelector('button')!
    expect(button.getAttribute('aria-label')).toMatch(/^Staging: Will be deleted on /)
    expect(button.querySelector('svg')).not.toBeNull()
    expect(button.querySelector('[role="status"]')).toBeNull()

    await act(async () => button.click())
    expect(onOpenDeleted).toHaveBeenCalledWith('env-2')
    // It changes nothing about which envs are shown
    expect(onToggle).not.toHaveBeenCalled()
    expect(onSolo).not.toHaveBeenCalled()
  })

  it('is not counted as a shown env: two live envs are not one isolated', async () => {
    await render(true)
    // Columns, not the tabs of one env shown alone
    expect(container.querySelector('button[title^="Show only Development"]')).not.toBeNull()
    expect(container.querySelector('[aria-current]')).toBeNull()
  })

  it('shows a spinner once it is being deleted', async () => {
    await render(false)
    expect(header().dataset.deleted).toBe('deleting')

    const button = header().querySelector('button')!
    expect(button.getAttribute('aria-label')).toBe('Staging: Being deleted')
    expect(button.querySelector('[role="status"]')).not.toBeNull()
  })

  it("can be neither dragged nor resized, and has none of an env column's controls", async () => {
    await render(true)
    expect(header().getAttribute('draggable')).toBeNull()
    expect(header().querySelector('[role="separator"]')).toBeNull()
    expect(header().querySelectorAll('button')).toHaveLength(1)
    // The env beside it keeps its own: it can still be dragged
    const live = container.querySelector<HTMLElement>(
      'th:has(button[title^="Show only Production"])'
    )!
    expect(live.getAttribute('draggable')).toBe('true')
  })
})

describe('SecretsGridHeader env tabs', () => {
  let container: HTMLDivElement
  let root: Root
  const onSolo = jest.fn()
  const onToggle = jest.fn()
  const onShowAll = jest.fn()

  const render = ({
    shown,
    envCount = 3,
    restoreCount = 0,
    dirty = [],
    loading = [],
  }: {
    shown: string[]
    envCount?: number
    restoreCount?: number
    dirty?: string[]
    loading?: string[]
  }) =>
    act(async () => {
      root.render(
        <table>
          <SecretsGridHeader
            columns={
              ENVS.filter((environment: { id: string }) => shown.includes(environment.id)).map(
                (environment: { id: string }) => ({
                  env: environment,
                  checked: !loading.includes(environment.id),
                  pending: loading.includes(environment.id),
                })
              ) as never
            }
            appId="app-1"
            canCreateEnvironments={false}
            allowReordering
            dirtyEnvIds={new Set(dirty)}
            envCount={envCount}
            restoreCount={restoreCount}
            environments={ENVS.slice(0, envCount) as never}
            onToggle={onToggle}
            onSolo={onSolo}
            onShowAll={onShowAll}
            onMove={() => {}}
            onDrop={() => {}}
            onExport={() => {}}
            revealedEnvIds={new Set()}
            onToggleReveal={() => {}}
            keyColumnId="key:app-1"
            onResizePreview={() => {}}
            onResize={() => {}}
            newEnvironmentRef={{ current: null }}
            envContents={() => null}
          />
        </table>
      )
    })
  // Leaves out the strip's hidden copy, which only measures the tabs
  const shown = (selector: string) =>
    [...document.querySelectorAll<HTMLElement>(selector)].filter((el) => !el.closest('[inert]'))
  const nameButton = (name: string) =>
    shown('thead button').find((button) => button.title.startsWith(`Show only ${name} ·`))
  const closedTab = (name: string) =>
    shown('button').find((button) => button.title.startsWith(`Show ${name} ·`))
  const addButton = (name: string) => shown(`button[aria-label="Show ${name} alongside"]`)[0]
  const openMenu = (envName: string) =>
    act(async () =>
      container.querySelector<HTMLButtonElement>(`button[title="${envName} options"]`)!.click()
    )
  const menuItem = (label: string) =>
    [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(
      (item) => item.textContent === label
    )

  beforeAll(() => {
    // The menus' anchoring and the tab strip watch sizes; jsdom has no ResizeObserver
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
    onSolo.mockClear()
    onToggle.mockClear()
    onShowAll.mockClear()
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it("has no checkbox: an env's name shows only that env, a shift-click hides it", async () => {
    await render({ shown: ['env-1', 'env-2'] })
    expect(container.querySelector('[role="checkbox"], input[type="checkbox"]')).toBeNull()

    const staging = nameButton('Staging')!
    await act(async () => staging.click())
    expect(onSolo).toHaveBeenCalledWith('env-2')

    await act(async () => {
      staging.dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: true }))
    })
    expect(onToggle).toHaveBeenCalledWith('env-2')
    expect(onSolo).toHaveBeenCalledTimes(1)
  })

  it('with one env shown, holds every env as a tab, in column order', async () => {
    await render({ shown: ['env-2'] })
    const tabs = shown('thead [aria-current], thead button[title*=" · Shift-click"]')
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Development', 'Staging', 'Production'])
    expect(container.querySelector('[aria-current]')!.textContent).toBe('Staging')
    // No column header of its own to click
    expect(nameButton('Staging')).toBeUndefined()
  })

  it('switches to a closed tab, or shows it alongside', async () => {
    await render({ shown: ['env-2'] })
    await act(async () => closedTab('Production')!.click())
    expect(onSolo).toHaveBeenCalledWith('env-3')

    await act(async () => addButton('Development').click())
    expect(onToggle).toHaveBeenCalledWith('env-1')

    await act(async () => {
      closedTab('Production')!.dispatchEvent(
        new MouseEvent('click', { bubbles: true, shiftKey: true })
      )
    })
    expect(onToggle).toHaveBeenLastCalledWith('env-3')
    expect(onSolo).toHaveBeenCalledTimes(1)
  })

  it('goes back to the envs shown before from the open tab, which carries its tools', async () => {
    await render({ shown: ['env-2'], restoreCount: 2 })
    const open = container.querySelector<HTMLButtonElement>('[aria-current]')!
    expect(open.title).toBe('Show all environments')
    await act(async () => open.click())
    expect(onSolo).toHaveBeenCalledWith('env-2')

    // Its reveal and options sit beside its name
    const tab = open.parentElement!
    expect(tab.querySelector(`button[aria-label="Reveal Staging's values"]`)).not.toBeNull()
    expect(tab.querySelector('button[title="Staging options"]')).not.toBeNull()
  })

  it('with several shown, folds the closed envs into "+N more", which shows them alongside', async () => {
    await render({ shown: ['env-1', 'env-2'] })
    const pinned = container.querySelector<HTMLElement>('thead th[data-pinned]')!
    const more = [...pinned.querySelectorAll('button')].find((button) =>
      button.textContent?.startsWith('+1 more')
    )!
    await act(async () => more.click())
    const production = shown('button').find(
      (button) => button.title === 'Show Production alongside'
    )!
    await act(async () => production.click())
    expect(onToggle).toHaveBeenCalledWith('env-3')
    expect(onSolo).not.toHaveBeenCalled()

    await act(async () => more.click())
    const showAll = shown('button').find(
      (button) => button.textContent === 'Show all environments'
    )!
    await act(async () => showAll.click())
    expect(onShowAll).toHaveBeenCalledTimes(1)
  })

  it("lights up a column's header while a cell in it is pointed at, but not the tab bar", async () => {
    // The grid marks the header with data-hovered; its classes decide whether that shows
    const lights = () =>
      container
        .querySelector<HTMLElement>('thead th[data-env-column]')!
        .className.includes('data-[hovered]:')
    await render({ shown: ['env-1', 'env-2'] })
    expect(lights()).toBe(true)
    await render({ shown: ['env-2'] })
    expect(lights()).toBe(false)
  })

  it('folds nothing with every env shown', async () => {
    await render({ shown: ['env-1', 'env-2', 'env-3'] })
    expect(container.querySelector('thead th[data-pinned]')).toBeNull()
    expect(container.querySelector('[aria-current]')).toBeNull()
  })

  it('leaves the name plain in an app with one env: there is nothing to switch to', async () => {
    await render({ shown: ['env-1'], envCount: 1 })
    expect(nameButton('Development')).toBeUndefined()
    expect(container.querySelector('[aria-current]')).toBeNull()
    expect(container.textContent).toContain('Development')
    await openMenu('Development')
    expect(menuItem('Export as .env')).toBeDefined()
    expect(menuItem('Hide Development')).toBeUndefined()
  })

  it('hides an env from its menu, undeployed changes and all: they stay for the next deploy', async () => {
    await render({ shown: ['env-1', 'env-2'], dirty: ['env-1'] })
    await openMenu('Development')
    await act(async () => menuItem('Hide Development')!.click())
    expect(onToggle).toHaveBeenCalledWith('env-1')
  })

  it('marks a closed tab whose env holds undeployed changes', async () => {
    await render({ shown: ['env-2'], dirty: ['env-1'] })
    const marks = shown('[role="img"][aria-label$="undeployed changes"]')
    expect(marks.map((mark) => mark.getAttribute('aria-label'))).toEqual([
      'Development has undeployed changes',
    ])
  })

  it("offers the way back in the open tab's menu, and keeps it shown", async () => {
    await render({ shown: ['env-2'], restoreCount: 2 })
    await openMenu('Staging')
    expect(menuItem('Show only Staging')).toBeUndefined()
    expect(menuItem('Hide Staging')!.title).toBe('At least one environment stays shown')
    await act(async () => menuItem('Show all environments')!.click())
    expect(onSolo).toHaveBeenCalledWith('env-2')

    // Back to some of the envs, not all of them
    await render({ shown: ['env-2'], restoreCount: 1 })
    await openMenu('Staging')
    expect(menuItem('Show the environments shown before')).toBeDefined()
  })

  it('gives a column still loading no controls, and counts it as shown', async () => {
    await render({ shown: ['env-1', 'env-3'], loading: ['env-3'] })
    const production = container.querySelector<HTMLElement>('th[title="Loading Production…"]')!
    expect(production.querySelector('button')).toBeNull()
    expect(production.getAttribute('draggable')).toBeNull()
    // Development isn't the only env shown: it's a column, its name isolates it
    expect(nameButton('Development')).toBeDefined()
    expect(container.querySelector('[aria-current]')).toBeNull()
  })
})
