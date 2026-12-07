import React, { act } from 'react'
import { createRoot } from 'react-dom/client'

const activateLicense = jest.fn()
const toastSuccess = jest.fn()
let instanceLicense: { id: string; organisationName: string; fromEnvironment: boolean } | null
let canUpdateBilling: boolean

jest.mock(
  '@/graphql/mutations/billing/activateLicense.gql',
  () => ({ ActivateLicenseOp: 'ActivateLicenseOp' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/queries/getOrganisations.gql',
  () => ({ GetOrganisations: 'GetOrganisations' }),
  {
    virtual: true,
  }
)
jest.mock(
  '@/graphql/queries/organisation/getInstanceLicense.gql',
  () => ({ GetInstanceLicense: 'GetInstanceLicense' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/queries/organisation/getOrganisationLicense.gql',
  () => ({ GetOrgLicense: 'GetOrgLicense' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/queries/organisation/getOrganisationPlan.gql',
  () => ({ GetOrganisationPlan: 'GetOrganisationPlan' }),
  { virtual: true }
)
jest.mock('@apollo/client', () => ({
  useMutation: () => [activateLicense, { loading: false }],
  useQuery: () => ({ data: { license: instanceLicense } }),
}))
jest.mock('react-toastify', () => ({ toast: { success: (m: string) => toastSuccess(m) } }))
jest.mock('@/utils/access/permissions', () => ({ userHasPermission: () => canUpdateBilling }))
jest.mock('@/contexts/organisationContext', () => {
  const React = require('react')
  return {
    organisationContext: React.createContext({
      activeOrganisation: { id: 'org-1', name: 'acme', plan: 'FR', role: { permissions: '{}' } },
    }),
  }
})

import { LicenseActivation } from '@/ee/billing/LicenseActivation'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const DAY_MS = 24 * 60 * 60 * 1000

const licenseExpiringIn = (days: number, id = 'lic_current') =>
  ({
    id,
    customerName: 'Acme Inc',
    plan: 'EN',
    expiresAt: new Date(Date.now() + days * DAY_MS).toISOString(),
  }) as never

const render = async (license: never | null = null) => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  await act(async () => {
    createRoot(container).render(<LicenseActivation license={license} />)
  })
  return container
}

const keyField = (container: HTMLElement) =>
  container.querySelector('textarea') as HTMLTextAreaElement | null

const button = (container: HTMLElement, label: string) =>
  Array.from(container.querySelectorAll('button')).find((b) => b.textContent === label) as
    | HTMLButtonElement
    | undefined

const type = async (field: HTMLTextAreaElement, value: string) => {
  const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setValue.call(field, value)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

const submit = async (container: HTMLElement) => {
  await act(async () => {
    container
      .querySelector('form')!
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
}

beforeEach(() => {
  activateLicense.mockReset()
  activateLicense.mockResolvedValue({})
  toastSuccess.mockReset()
  instanceLicense = null
  canUpdateBilling = true
  document.body.innerHTML = ''
})

describe('with no license', () => {
  it('shows the form to activate one', async () => {
    const container = await render()

    expect(keyField(container)).not.toBeNull()
    expect(button(container, 'Activate license')).toBeDefined()
    expect(button(container, 'Cancel')).toBeUndefined()
  })

  it('sends the pasted key for this organisation and keeps the error toast off', async () => {
    const container = await render()

    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(activateLicense).toHaveBeenCalledTimes(1)
    const options = activateLicense.mock.calls[0][0]
    expect(options.variables).toEqual({
      organisationId: 'org-1',
      license: 'phase_license:v1:abc:def',
    })
    expect(options.context).toEqual({ suppressGlobalErrorToast: true })
    expect(options.refetchQueries.map((q: { query: string }) => q.query)).toEqual([
      'GetOrgLicense',
      'GetOrganisationPlan',
      'GetOrganisations',
      'GetInstanceLicense',
    ])
    expect(toastSuccess).toHaveBeenCalledWith('License activated')
    expect(keyField(container)!.value).toBe('')
  })

  it('shows why a key was refused and keeps it in the field', async () => {
    activateLicense.mockRejectedValue(new Error('This license expired on 2026-01-31.'))
    const container = await render()

    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(container.querySelector('[role="alert"]')!.textContent).toBe(
      'This license expired on 2026-01-31.'
    )
    expect(keyField(container)!.value).toBe('phase_license:v1:abc:def')
    expect(toastSuccess).not.toHaveBeenCalled()
  })

  it('cannot be submitted empty', async () => {
    const container = await render()

    expect(button(container, 'Activate license')!.disabled).toBe(true)
    await type(keyField(container)!, '  \n')
    expect(button(container, 'Activate license')!.disabled).toBe(true)
  })

  it('offers nothing to a member who cannot update billing', async () => {
    canUpdateBilling = false
    const container = await render()

    expect(keyField(container)).toBeNull()
    expect(container.querySelector('button')).toBeNull()
    expect(container.textContent).toContain('No license is activated for acme.')
  })
})

describe('with a license', () => {
  it('keeps the form closed until renewing', async () => {
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).toContain('Phase Enterprise')
    expect(keyField(container)).toBeNull()

    await act(async () => button(container, 'Renew license')!.click())

    expect(keyField(container)).not.toBeNull()
    expect(button(container, 'Cancel')).toBeDefined()
  })

  it('closes the form again after a renewal', async () => {
    const container = await render(licenseExpiringIn(200))
    await act(async () => button(container, 'Renew license')!.click())

    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(toastSuccess).toHaveBeenCalledWith('License renewed')
    expect(keyField(container)).toBeNull()
  })

  it('warns when it expires within 30 days', async () => {
    expect((await render(licenseExpiringIn(200))).textContent).not.toContain('This license expires')
    expect((await render(licenseExpiringIn(12))).textContent).toContain('This license expires')
  })

  it('opens the form once it has expired', async () => {
    const container = await render(licenseExpiringIn(-3))

    expect(container.textContent).toContain('This license has expired.')
    expect(keyField(container)).not.toBeNull()
    expect(button(container, 'Cancel')).toBeUndefined()
  })

  it('shows no renew option to a member who cannot update billing', async () => {
    canUpdateBilling = false
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).toContain('Phase Enterprise')
    expect(container.querySelector('button')).toBeNull()
  })
})

describe('with PHASE_LICENSE_OFFLINE set', () => {
  it('says the current license comes from it', async () => {
    instanceLicense = { id: 'lic_current', organisationName: 'acme', fromEnvironment: true }
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).toContain(
      'This license comes from the PHASE_LICENSE_OFFLINE environment variable.'
    )
  })

  it('says it is no longer in use once another license replaced it', async () => {
    instanceLicense = { id: 'lic_old', organisationName: 'acme', fromEnvironment: true }
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).toContain(
      'PHASE_LICENSE_OFFLINE is still set to an earlier license (lic_old). It is no longer in use'
    )
  })

  it('says nothing about a license for another organisation', async () => {
    instanceLicense = { id: 'lic_other', organisationName: 'globex', fromEnvironment: true }
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).not.toContain('PHASE_LICENSE_OFFLINE')
  })

  it('says nothing when the instance license was not read from it', async () => {
    instanceLicense = { id: 'lic_current', organisationName: 'acme', fromEnvironment: false }
    const container = await render(licenseExpiringIn(200))

    expect(container.textContent).not.toContain('PHASE_LICENSE_OFFLINE')
  })
})
