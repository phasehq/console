import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { ApiEnvironmentSyncStatusChoices as Status } from '@/apollo/graphql'
import { SyncStatusIndicator } from '@/components/syncing/SyncStatusIndicator'
import { translatePage } from '@/tests/helpers/pageTranslation'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('SyncStatusIndicator', () => {
  let container: HTMLDivElement
  let root: Root

  const render = async (status: Status, showLabel = true) => {
    await act(async () =>
      root.render(<SyncStatusIndicator status={status} showLabel={showLabel} />)
    )
  }

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  // Translation replaces the label's text node, which the next status' icon can't go in before
  it('follows a sync to its end on a translated page', async () => {
    await render(Status.InProgress)
    translatePage(container)

    await render(Status.Completed)
    expect(container.textContent).toBe('Synced')
    expect(container.querySelectorAll('svg')).toHaveLength(1)

    translatePage(container)
    await render(Status.Failed)
    expect(container.textContent).toBe('Failed')
  })

  it('drops its label on a translated page', async () => {
    await render(Status.Completed)
    translatePage(container)

    await render(Status.Completed, false)
    expect(container.textContent).toBe('')
  })
})
