import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import {
  EnvSelectionProvider,
  useEnvSelection,
} from '@/app/[team]/apps/[app]/_components/EnvSelectionProvider'

jest.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const ALL = ['dev', 'staging', 'prod']

describe('EnvSelectionProvider', () => {
  let container: HTMLDivElement
  let root: Root
  let selection: ReturnType<typeof useEnvSelection>

  const Probe = () => {
    selection = useEnvSelection()
    return null
  }

  beforeEach(async () => {
    window.history.replaceState(null, '', '/acme/apps/app-1')
    localStorage.setItem('phase-env-selection-app-1', JSON.stringify(['staging', 'prod']))
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    jest.clearAllMocks()
    await act(async () =>
      root.render(
        <EnvSelectionProvider appId="app-1">
          <Probe />
        </EnvSelectionProvider>
      )
    )
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    localStorage.clear()
  })

  it('shows only one environment, then goes back to what was shown', async () => {
    await act(async () => selection.soloEnv('prod', ALL))
    expect(selection.selectedEnvIds).toEqual(['prod'])
    expect(selection.restoreCount('prod', ALL)).toBe(1)

    await act(async () => selection.soloEnv('prod', ALL))
    expect(selection.selectedEnvIds).toEqual(['staging', 'prod'])
  })

  it('keeps the isolated environment when going back, even one hidden before', async () => {
    // "Only" in the Environments menu isolates an env that was hidden
    await act(async () => selection.soloEnv('dev', ALL))
    expect(selection.restoreCount('dev', ALL)).toBe(2)

    await act(async () => selection.soloEnv('dev', ALL))
    expect(selection.selectedEnvIds).toBeNull()
  })

  it('keeps the way back to what was shown while switching from one environment to another', async () => {
    const all = ['dev', 'staging', 'prod', 'qa']
    await act(async () => selection.soloEnv('prod', all))
    // As tabs switch: Development alone, then QA alone
    await act(async () => selection.soloEnv('dev', all))
    await act(async () => selection.soloEnv('qa', all))
    expect(selection.selectedEnvIds).toEqual(['qa'])
    expect(selection.restoreCount('qa', all)).toBe(2)

    await act(async () => selection.soloEnv('qa', all))
    expect(selection.selectedEnvIds).toEqual(['staging', 'prod', 'qa'])
  })

  it('shows every environment when what was shown before is not known', async () => {
    await act(async () => selection.toggleEnv('staging', ALL))
    expect(selection.selectedEnvIds).toEqual(['prod'])
    expect(selection.restoreCount('prod', ALL)).toBe(2)

    await act(async () => selection.soloEnv('prod', ALL))
    expect(selection.selectedEnvIds).toBeNull()
  })

  it('hides and switches environments freely: undeployed changes stay for the next deploy', async () => {
    await act(async () => selection.toggleEnv('staging', ALL))
    expect(selection.selectedEnvIds).toEqual(['prod'])
    await act(async () => selection.soloEnv('dev', ALL))
    expect(selection.selectedEnvIds).toEqual(['dev'])
  })

  describe('starting a phone on one environment', () => {
    // A fresh page: the provider forgets what it did, storage doesn't
    const reopen = (key: string) =>
      act(async () =>
        root.render(
          <EnvSelectionProvider key={key} appId="app-1">
            <Probe />
          </EnvSelectionProvider>
        )
      )

    it('narrows to the first environment shown, with the way back to the others', async () => {
      await act(async () => selection.startOnOneEnv(ALL))
      expect(selection.selectedEnvIds).toEqual(['staging'])
      expect(selection.restoreCount('staging', ALL)).toBe(1)
      await act(async () => selection.soloEnv('staging', ALL))
      expect(selection.selectedEnvIds).toEqual(['prod', 'staging'])
    })

    it('does so once per app: environments shown again since stay shown', async () => {
      await act(async () => selection.startOnOneEnv(ALL))
      await act(async () => selection.showAllEnvs())
      await act(async () => selection.startOnOneEnv(ALL))
      expect(selection.selectedEnvIds).toBeNull()

      await reopen('later')
      await act(async () => selection.startOnOneEnv(ALL))
      expect(selection.selectedEnvIds).toBeNull()
    })

    it("leaves a link's environments as they are, and starts on one the next time", async () => {
      window.history.replaceState(null, '', '/acme/apps/app-1?envs=dev,prod')
      await reopen('link')
      await act(async () => selection.startOnOneEnv(ALL))
      expect(selection.selectedEnvIds).toEqual(['dev', 'prod'])

      window.history.replaceState(null, '', '/acme/apps/app-1')
      await reopen('later')
      await act(async () => selection.startOnOneEnv(ALL))
      expect(selection.selectedEnvIds).toEqual(['staging'])
    })
  })
})
