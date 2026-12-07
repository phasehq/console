import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import {
  ApiSecretEventEventTypeChoices,
  ApiSecretEventTypeChoices,
  SecretEventType,
  SecretType,
} from '@/apollo/graphql'
import { SecretPropertyDiffs } from '@/components/environments/secrets/SecretPropertyDiffs'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

// A sealed event's value always resolves to ''
const sealedWrite = (fields: Partial<SecretEventType> = {}) =>
  ({
    id: 'e0',
    key: 'TOKEN',
    value: '',
    type: ApiSecretEventTypeChoices.Sealed,
    path: '/',
    tags: [],
    comment: '',
    eventType: ApiSecretEventEventTypeChoices.U,
    sealedValueChanged: false,
    ...fields,
  }) as SecretEventType

describe('SecretPropertyDiffs', () => {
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

  const renderChange = (current: SecretEventType) =>
    act(async () =>
      root.render(
        <SecretPropertyDiffs
          secret={{ id: 's1', history: [sealedWrite(), current] } as unknown as SecretType}
          historyItem={current}
          index={1}
          handlePropertyChange={() => {}}
          onRestore={() => {}}
        />
      )
    )

  it('lists an overwritten sealed value without showing it', async () => {
    await renderChange(sealedWrite({ id: 'e1', sealedValueChanged: true }))

    expect(container.textContent).toBe('VALUE:Changed (sealed)')
  })

  it('lists no value change for an edit that kept the sealed value', async () => {
    await renderChange(sealedWrite({ id: 'e1', comment: 'rotated monthly' }))

    expect(container.textContent).toContain('COMMENT:')
    expect(container.textContent).not.toContain('VALUE:')
  })
})
