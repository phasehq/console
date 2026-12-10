import React, { act } from 'react'
import { createRoot } from 'react-dom/client'

const activateLicense = jest.fn()
const toastSuccess = jest.fn()
let license: { id: string } | null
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
  useQuery: (query: string) => ({
    data:
      query === 'GetOrgLicense' ? { organisationLicense: license } : { license: instanceLicense },
  }),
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
      React.useImperativeHandle(ref, () => ({ closeModal: () => setOpen(false) }))
      return open ? React.createElement('div', { 'data-dialog': title }, children) : null
    }),
  }
})

import { LicenseActivation, RenewLicenseDialog } from '@/ee/billing/LicenseActivation'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const render = async (element: React.ReactElement) => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  await act(async () => {
    createRoot(container).render(element)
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
  license = null
  instanceLicense = null
  canUpdateBilling = true
  document.body.innerHTML = ''
})

describe('activating a license', () => {
  it('says how to get a license above the field for the key', async () => {
    const container = await render(<LicenseActivation />)

    expect(container.textContent).toContain(
      'Please contact us at info@phase.dev or get in touch via Slack to request an upgrade.'
    )
    expect(keyField(container)).not.toBeNull()
    expect(button(container, 'Activate license')).toBeDefined()
  })

  it('sends the pasted key for this organisation and keeps the error toast off', async () => {
    const onSuccess = jest.fn()
    const container = await render(<LicenseActivation onSuccess={onSuccess} />)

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
    expect(onSuccess).toHaveBeenCalledTimes(1)
    expect(keyField(container)!.value).toBe('')
  })

  it('shows why a key was refused and keeps it in the field', async () => {
    activateLicense.mockRejectedValue(new Error('This license expired on 2026-01-31.'))
    const onSuccess = jest.fn()
    const container = await render(<LicenseActivation onSuccess={onSuccess} />)

    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(container.querySelector('[role="alert"]')!.textContent).toBe(
      'This license expired on 2026-01-31.'
    )
    expect(keyField(container)!.value).toBe('phase_license:v1:abc:def')
    expect(toastSuccess).not.toHaveBeenCalled()
    expect(onSuccess).not.toHaveBeenCalled()
  })

  it('cannot be submitted empty', async () => {
    const container = await render(<LicenseActivation />)

    expect(button(container, 'Activate license')!.disabled).toBe(true)
    await type(keyField(container)!, '  \n')
    expect(button(container, 'Activate license')!.disabled).toBe(true)
  })

  it('only tells a member who cannot update billing whom to contact', async () => {
    canUpdateBilling = false
    const container = await render(<LicenseActivation />)

    expect(container.textContent).toContain('Please contact us at info@phase.dev')
    expect(keyField(container)).toBeNull()
    expect(container.querySelector('button')).toBeNull()
  })
})

describe('renewing a license', () => {
  it('words the form for a renewal', async () => {
    const container = await render(<LicenseActivation renew />)

    expect(container.textContent).toContain('to request a renewal.')
    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(button(container, 'Renew license')).toBeDefined()
    expect(toastSuccess).toHaveBeenCalledWith('License renewed')
  })

  it('opens from its own dialog, which closes once the license is renewed', async () => {
    const container = await render(<RenewLicenseDialog />)

    expect(container.querySelector('[data-dialog="Renew license"]')!.textContent).toContain(
      'Paste a new license key to renew the license for acme.'
    )

    await type(keyField(container)!, 'phase_license:v1:abc:def')
    await submit(container)

    expect(container.querySelector('[data-dialog]')).toBeNull()
  })
})

describe('with PHASE_LICENSE_OFFLINE set', () => {
  beforeEach(() => {
    license = { id: 'lic_current' }
  })

  it('says the current license comes from it', async () => {
    instanceLicense = { id: 'lic_current', organisationName: 'acme', fromEnvironment: true }
    const container = await render(<LicenseActivation />)

    expect(container.textContent).toContain(
      'The current license comes from the PHASE_LICENSE_OFFLINE environment variable. A license key activated here replaces it.'
    )
  })

  it('says it is no longer in use once another license replaced it', async () => {
    instanceLicense = { id: 'lic_old', organisationName: 'acme', fromEnvironment: true }
    const container = await render(<LicenseActivation />)

    expect(container.textContent).toContain(
      'PHASE_LICENSE_OFFLINE is still set to an earlier license (lic_old). It is no longer in use'
    )
  })

  it('says nothing about a license for another organisation', async () => {
    instanceLicense = { id: 'lic_other', organisationName: 'globex', fromEnvironment: true }
    const container = await render(<LicenseActivation />)

    expect(container.textContent).not.toContain('PHASE_LICENSE_OFFLINE')
  })

  it('says nothing when the instance license was not read from it', async () => {
    instanceLicense = { id: 'lic_current', organisationName: 'acme', fromEnvironment: false }
    const container = await render(<LicenseActivation />)

    expect(container.textContent).not.toContain('PHASE_LICENSE_OFFLINE')
  })

  it('says nothing to an organisation with no license', async () => {
    license = null
    instanceLicense = { id: 'lic_env', organisationName: 'acme', fromEnvironment: true }
    const container = await render(<LicenseActivation />)

    expect(container.textContent).not.toContain('PHASE_LICENSE_OFFLINE')
  })
})
