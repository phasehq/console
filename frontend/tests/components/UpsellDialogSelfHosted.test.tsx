import React, { act } from 'react'
import { createRoot } from 'react-dom/client'

// Use the App Router implementation of next/dynamic (what the console runs on).
jest.mock('next/dynamic', () => jest.requireActual('next/dist/shared/lib/app-dynamic'))
jest.mock('@/utils/appConfig', () => ({ isCloudHosted: () => false }))
jest.mock('@/utils/access/permissions', () => ({ userHasPermission: () => true }))
jest.mock(
  '@/graphql/queries/organisation/getOrganisationPlan.gql',
  () => ({ GetOrganisationPlan: {} }),
  { virtual: true }
)
jest.mock('@apollo/client', () => ({
  useQuery: () => ({ data: { organisationPlan: { seatsUsed: { total: 3 } } }, loading: false }),
}))
jest.mock('@/contexts/organisationContext', () => {
  const React = require('react')
  return { organisationContext: React.createContext({ activeOrganisation: null }) }
})
// Render the dialog open, with a way to tell that it was closed.
jest.mock('@/components/common/GenericDialog', () => {
  const React = require('react')
  return {
    __esModule: true,
    default: React.forwardRef(function GenericDialog(
      { children }: { children: React.ReactNode },
      ref: React.Ref<{ closeModal: () => void }>
    ) {
      const [open, setOpen] = React.useState(true)
      React.useImperativeHandle(ref, () => ({
        openModal: () => {},
        closeModal: () => setOpen(false),
      }))
      return open ? React.createElement('div', { 'data-testid': 'dialog' }, children) : null
    }),
  }
})
jest.mock('@/ee/billing/LicenseActivation', () => {
  const React = require('react')
  return {
    LicenseActivation: ({ onSuccess }: { onSuccess: () => void }) =>
      React.createElement('button', { id: 'license-activation', onClick: onSuccess }),
  }
})

import { UpsellDialog } from '@/components/settings/organisation/UpsellDialog'
import { organisationContext } from '@/contexts/organisationContext'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

it('offers license activation on a self-hosted instance and closes once a license is activated', async () => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)

  act(() => {
    root.render(
      <organisationContext.Provider
        value={{ activeOrganisation: { id: 'org', plan: 'FR' } } as never}
      >
        <UpsellDialog buttonLabel="Upgrade" />
      </organisationContext.Provider>
    )
  })

  for (let i = 0; i < 5; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
  }

  expect(container.textContent).toContain('Get access to all the features in Phase Enterprise')
  const activation = container.querySelector('#license-activation') as HTMLButtonElement
  expect(activation).not.toBeNull()

  await act(async () => activation.click())
  expect(container.querySelector('[data-testid=dialog]')).toBeNull()

  await act(async () => root.unmount())
  container.remove()
})
