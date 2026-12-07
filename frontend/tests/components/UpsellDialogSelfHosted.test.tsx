import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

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
      { title, children }: { title: string; children: React.ReactNode },
      ref: React.Ref<{ closeModal: () => void }>
    ) {
      const [open, setOpen] = React.useState(true)
      React.useImperativeHandle(ref, () => ({
        openModal: () => {},
        closeModal: () => setOpen(false),
      }))
      return open
        ? React.createElement('div', { 'data-testid': 'dialog', 'data-title': title }, children)
        : null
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

import { ApiOrganisationPlanChoices } from '@/apollo/graphql'
import { UpsellDialog } from '@/components/settings/organisation/UpsellDialog'
import { organisationContext } from '@/contexts/organisationContext'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

let root: Root

const render = async (
  plan: ApiOrganisationPlanChoices,
  props: Partial<React.ComponentProps<typeof UpsellDialog>> = {}
) => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)

  act(() => {
    root.render(
      <organisationContext.Provider value={{ activeOrganisation: { id: 'org', plan } } as never}>
        <UpsellDialog buttonLabel="Upgrade" {...props} />
      </organisationContext.Provider>
    )
  })

  for (let i = 0; i < 5; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
  }

  return container
}

const dialogTitle = (container: HTMLElement) =>
  container.querySelector('[data-testid=dialog]')!.getAttribute('data-title')

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
})

it('offers license activation on a self-hosted instance and closes once a license is activated', async () => {
  const container = await render(ApiOrganisationPlanChoices.Fr)

  const activation = container.querySelector('#license-activation') as HTMLButtonElement
  expect(activation).not.toBeNull()

  await act(async () => activation.click())
  expect(container.querySelector('[data-testid=dialog]')).toBeNull()
})

describe('the plan it names', () => {
  it('is neither for a Free organisation, which can move to Pro or Enterprise', async () => {
    const container = await render(ApiOrganisationPlanChoices.Fr)

    expect(dialogTitle(container)).toBe('Upgrade')
    expect(container.textContent).toContain('Get access to the features in Phase Pro or Enterprise')
  })

  it('is Enterprise for a Pro organisation', async () => {
    const container = await render(ApiOrganisationPlanChoices.Pr)

    expect(dialogTitle(container)).toBe('Upgrade to Enterprise')
    expect(container.textContent).toContain('Get access to all the features in Phase Enterprise')
  })

  it('is the plan the caller asks for', async () => {
    const container = await render(ApiOrganisationPlanChoices.Fr, {
      targetPlan: ApiOrganisationPlanChoices.Pr,
    })

    expect(dialogTitle(container)).toBe('Upgrade to Pro')
    expect(container.textContent).toContain('Get access to all the features in Phase Pro')
    expect(container.textContent).not.toContain('Enterprise')
  })

  it('is the one in the title the caller gives', async () => {
    const container = await render(ApiOrganisationPlanChoices.Fr, {
      title: 'Upgrade to Pro to create Teams',
    })

    expect(dialogTitle(container)).toBe('Upgrade to Pro to create Teams')
    expect(container.textContent).not.toContain('Pro or Enterprise')
  })
})
