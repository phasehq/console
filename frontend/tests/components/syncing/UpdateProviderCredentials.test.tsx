import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

const SAVED_EXTERNAL_ID = 'saved-external-id'
const NEW_EXTERNAL_ID = '0f3c9a1e5b7d4c2a8e6f1b3d5a7c9e0f0f3c9a1e5b7d4c2a8e6f1b3d5a7c9e0f'
const ROLE_ARN = 'arn:aws:iam::123456789012:role/phase-integration'

const generateExternalId = jest.fn()
const updateCredentials = jest.fn()

jest.mock('@/graphql/queries/syncing/getServerKey.gql', () => ({ __esModule: true, default: 'GetServerKey' }), {
  virtual: true,
})
jest.mock('@/graphql/queries/syncing/getSavedCredentials.gql', () => ({ __esModule: true, default: 'GetSavedCredentials' }), {
  virtual: true,
})
jest.mock('@/graphql/mutations/syncing/updateProviderCreds.gql', () => ({ __esModule: true, default: 'UpdateCreds' }), {
  virtual: true,
})
jest.mock(
  '@/graphql/mutations/syncing/validateRotationCredentials.gql',
  () => ({ __esModule: true, default: 'ValidateRotation' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/mutations/syncing/aws/generateAwsExternalId.gql',
  () => ({ __esModule: true, default: 'GenerateExternalId' }),
  { virtual: true }
)
jest.mock('@apollo/client', () => ({
  useQuery: () => ({ data: { serverPublicKey: 'server-public-key' } }),
  useMutation: (document: string) => [
    document === 'GenerateExternalId' ? generateExternalId : updateCredentials,
    { loading: false },
  ],
}))
// The values as the form hands them over, before they are encrypted to the server.
jest.mock('@/utils/syncing/general', () => ({
  encryptProviderCredentials: async (_provider: unknown, credentials: unknown) => credentials,
  isCredentialSecret: () => false,
}))
jest.mock('@/utils/access/permissions', () => ({ userHasPermission: () => true }))
jest.mock('react-toastify', () => ({ toast: { success: jest.fn(), error: jest.fn() } }))
jest.mock('@/contexts/organisationContext', () => {
  const { createContext } = jest.requireActual('react')
  return {
    organisationContext: createContext({
      activeOrganisation: { id: 'org-1', role: { permissions: '{}' } },
    }),
  }
})
jest.mock('@/components/syncing/ProviderIcon', () => ({ ProviderIcon: () => null }))
jest.mock('@/components/syncing/AWS/AWSRegionPicker', () => ({ AWSRegionPicker: () => null }))
jest.mock('@/components/syncing/Datadog/DatadogSitePicker', () => ({
  DatadogSitePicker: () => null,
}))
jest.mock('@/components/syncing/DeleteProviderCredentialDialog', () => ({
  DeleteProviderCredentialDialog: () => null,
}))
jest.mock('@/components/syncing/GCP/GCPWorkloadIdentityDetails', () => ({
  GCPWorkloadIdentityDetails: () => null,
}))

import { UpdateProviderCredentials } from '@/components/syncing/UpdateProviderCredentials'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const credential = (externalId?: string) =>
  ({
    id: 'cred-1',
    name: 'AWS role',
    credentials: JSON.stringify({
      role_arn: ROLE_ARN,
      region: 'eu-west-1',
      ...(externalId === undefined ? {} : { external_id: externalId }),
    }),
    provider: {
      id: 'aws_assume_role',
      name: 'AWS Assume Role',
      expectedCredentials: ['role_arn', 'region', 'external_id'],
      optionalCredentials: [],
    },
  }) as any

describe('UpdateProviderCredentials (AWS Assume Role)', () => {
  let container: HTMLDivElement
  let root: Root

  const button = (label: string) =>
    Array.from(container.querySelectorAll('button')).find(
      (candidate) => candidate.textContent?.trim() === label
    )

  const externalIdInput = () => container.querySelector('#aws-external-id') as HTMLInputElement

  const render = async (externalId?: string) => {
    await act(async () => {
      root.render(<UpdateProviderCredentials credential={credential(externalId)} />)
    })
  }

  beforeEach(() => {
    jest.clearAllMocks()
    generateExternalId.mockResolvedValue({
      data: { generateAwsExternalId: { externalId: NEW_EXTERNAL_ID } },
    })
    updateCredentials.mockResolvedValue({})
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    document.body.innerHTML = ''
  })

  it('shows the saved External ID to copy and not to edit', async () => {
    await render(SAVED_EXTERNAL_ID)

    expect(externalIdInput().value).toBe(SAVED_EXTERNAL_ID)
    expect(externalIdInput().readOnly).toBe(true)
    // The role ARN and the name are the only fields left to type in.
    expect(container.querySelectorAll('input:not([readonly])')).toHaveLength(2)
    expect(container.textContent).not.toContain('Optional')
    expect(generateExternalId).not.toHaveBeenCalled()
  })

  it('replaces the External ID only with one Phase generates', async () => {
    await render(SAVED_EXTERNAL_ID)

    await act(async () => button('Regenerate')!.click())

    expect(generateExternalId).toHaveBeenCalledWith({ variables: { organisationId: 'org-1' } })
    expect(externalIdInput().value).toBe(NEW_EXTERNAL_ID)
    expect(container.textContent).toContain('Add this new ID')

    await act(async () => button('Save')!.click())

    expect(updateCredentials).toHaveBeenCalledTimes(1)
    const variables = updateCredentials.mock.calls[0][0].variables
    expect(variables.credentialId).toBe('cred-1')
    expect(JSON.parse(variables.credentials)).toEqual({
      role_arn: ROLE_ARN,
      region: 'eu-west-1',
      external_id: NEW_EXTERNAL_ID,
    })
  })

  it('shows why a save was refused', async () => {
    updateCredentials.mockRejectedValue(
      new Error("Generate a new External ID to change this credential's role.")
    )
    await render(SAVED_EXTERNAL_ID)
    await act(async () => button('Regenerate')!.click())
    await act(async () => button('Save')!.click())

    expect(container.querySelector('[role="alert"]')!.textContent).toContain(
      'Generate a new External ID'
    )
  })

  it('offers to generate an External ID for a credential that has none', async () => {
    await render()

    expect(externalIdInput().value).toBe('')
    expect(button('Generate')).toBeDefined()
    expect(button('Regenerate')).toBeUndefined()
    expect(container.textContent).toContain('This credential has no External ID')
  })
})
