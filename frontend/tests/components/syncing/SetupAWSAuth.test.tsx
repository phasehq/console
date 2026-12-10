import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

const EXTERNAL_ID = '0f3c9a1e5b7d4c2a8e6f1b3d5a7c9e0f0f3c9a1e5b7d4c2a8e6f1b3d5a7c9e0f'
const ROLE_ARN = 'arn:aws:iam::123456789012:role/phase-integration'

let cloudHosted = false
const generateExternalId = jest.fn()
const saveCredentials = jest.fn()
const validateRole = jest.fn()
const validateInstance = jest.fn()

jest.mock('@/graphql/queries/syncing/getSavedCredentials.gql', () => ({ __esModule: true, default: 'GetSavedCredentials' }), {
  virtual: true,
})
jest.mock('@/graphql/mutations/syncing/saveNewProviderCreds.gql', () => ({ __esModule: true, default: 'SaveCreds' }), {
  virtual: true,
})
jest.mock(
  '@/graphql/queries/syncing/aws/validateAssumeRoleAuth.gql',
  () => ({ __esModule: true, default: 'ValidateInstance' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/queries/syncing/aws/validateAssumeRoleCredentials.gql',
  () => ({ __esModule: true, default: 'ValidateRole' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/mutations/syncing/aws/generateAwsExternalId.gql',
  () => ({ __esModule: true, default: 'GenerateExternalId' }),
  { virtual: true }
)
jest.mock('@apollo/client', () => ({
  useMutation: (document: string) => [
    document === 'GenerateExternalId' ? generateExternalId : saveCredentials,
    { loading: false },
  ],
  useLazyQuery: (document: string) => [
    document === 'ValidateRole' ? validateRole : validateInstance,
  ],
}))
jest.mock('@/utils/appConfig', () => ({ isCloudHosted: () => cloudHosted }))
// The values as the form hands them over, before they are encrypted to the server.
jest.mock('@/utils/syncing/general', () => ({
  encryptProviderCredentials: async (_provider: unknown, credentials: unknown) => credentials,
}))
jest.mock('react-toastify', () => ({ toast: { success: jest.fn(), error: jest.fn() } }))
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
}))
jest.mock('@/contexts/organisationContext', () => {
  const { createContext } = jest.requireActual('react')
  return { organisationContext: createContext({ activeOrganisation: { id: 'org-1' } }) }
})
jest.mock('@/components/syncing/ProviderIcon', () => ({ ProviderIcon: () => null }))
jest.mock('@/components/syncing/AWS/AWSRegionPicker', () => ({ AWSRegionPicker: () => null }))

import { SetupAWSAuth } from '@/components/syncing/AWS/SetupAWSAuth'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('SetupAWSAuth (Assume Role)', () => {
  let container: HTMLDivElement
  let root: Root
  const onComplete = jest.fn()

  const button = (label: string) =>
    Array.from(container.querySelectorAll('button')).find(
      (candidate) => candidate.textContent?.trim() === label
    )

  const externalIdInput = () => container.querySelector('#aws-external-id') as HTMLInputElement

  const render = async () => {
    await act(async () => {
      root.render(
        <SetupAWSAuth
          provider={{ id: 'aws' } as any}
          serverPublicKey="server-public-key"
          onComplete={onComplete}
          onBack={() => {}}
        />
      )
    })
  }

  const enterRoleArn = async (value: string) => {
    const input = container.querySelector(
      'input[placeholder^="arn:aws:iam"]'
    ) as HTMLInputElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(input, value)
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
  }

  const submit = async () => {
    await act(async () => {
      container
        .querySelector('form')!
        .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
  }

  const savedCredentials = () =>
    JSON.parse(saveCredentials.mock.calls[0][0].variables.credentials)

  beforeEach(() => {
    cloudHosted = false
    jest.clearAllMocks()
    generateExternalId.mockResolvedValue({
      data: { generateAwsExternalId: { externalId: EXTERNAL_ID } },
    })
    validateInstance.mockResolvedValue({ data: { validateAwsAssumeRoleAuth: { valid: true } } })
    validateRole.mockResolvedValue({
      data: {
        validateAwsAssumeRoleCredentials: { valid: true, message: 'ok', assumedRoleArn: 'arn' },
      },
    })
    saveCredentials.mockResolvedValue({})
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    document.body.innerHTML = ''
  })

  it('shows the External ID Phase generated, to copy and not to edit', async () => {
    await render()

    expect(generateExternalId).toHaveBeenCalledTimes(1)
    expect(generateExternalId).toHaveBeenCalledWith({ variables: { organisationId: 'org-1' } })
    expect(externalIdInput().value).toBe(EXTERNAL_ID)
    expect(externalIdInput().readOnly).toBe(true)
    expect(container.querySelector('button[title="Copy to clipboard"]')).not.toBeNull()
    expect(button('Generate')).toBeUndefined()
    expect(container.textContent).not.toContain('Optional')
  })

  it('cannot be saved until Phase has generated an External ID', async () => {
    generateExternalId.mockRejectedValue(new Error("You don't have permission"))
    await render()

    expect(container.textContent).toContain("You don't have permission")
    expect((button('Verify and save') as HTMLButtonElement).disabled).toBe(true)
  })

  it('checks the role with the generated ID, then saves both', async () => {
    await render()
    await enterRoleArn(` ${ROLE_ARN} `)
    await submit()

    expect(validateRole).toHaveBeenCalledWith(
      expect.objectContaining({
        variables: {
          organisationId: 'org-1',
          roleArn: ROLE_ARN,
          externalId: EXTERNAL_ID,
          region: expect.any(String),
        },
      })
    )
    expect(saveCredentials).toHaveBeenCalledTimes(1)
    expect(saveCredentials.mock.calls[0][0].variables.provider).toBe('aws_assume_role')
    expect(savedCredentials()).toEqual({
      role_arn: ROLE_ARN,
      region: expect.any(String),
      external_id: EXTERNAL_ID,
    })
    expect(onComplete).toHaveBeenCalled()
  })

  it('does not save a role that fails the check, unless asked to', async () => {
    validateRole.mockResolvedValue({
      data: {
        validateAwsAssumeRoleCredentials: { valid: false, message: "Phase couldn't assume this role." },
      },
    })
    await render()
    await enterRoleArn(ROLE_ARN)
    await submit()

    expect(saveCredentials).not.toHaveBeenCalled()
    expect(container.textContent).toContain("Phase couldn't assume this role.")

    await act(async () => button('Save anyway')!.click())

    expect(saveCredentials).toHaveBeenCalledTimes(1)
    expect(savedCredentials().external_id).toBe(EXTERNAL_ID)
  })

  it('stops at a warning about the role before saving', async () => {
    validateRole.mockResolvedValue({
      data: {
        validateAwsAssumeRoleCredentials: {
          valid: true,
          message: 'ok',
          warning: 'This role can be assumed without the External ID.',
          assumedRoleArn: 'arn',
        },
      },
    })
    await render()
    await enterRoleArn(ROLE_ARN)
    await submit()

    expect(saveCredentials).not.toHaveBeenCalled()
    expect(container.textContent).toContain('This role can be assumed without the External ID.')
    expect(button('Save anyway')).toBeDefined()
  })

  it('on Phase Cloud leaves the check to the server and shows why it refused', async () => {
    cloudHosted = true
    saveCredentials.mockRejectedValue(
      new Error('This role can be assumed without the External ID.')
    )
    await render()
    await enterRoleArn(ROLE_ARN)
    await submit()

    expect(validateRole).not.toHaveBeenCalled()
    expect(saveCredentials).toHaveBeenCalledTimes(1)
    expect(container.textContent).toContain('This role can be assumed without the External ID.')
    expect(button('Save anyway')).toBeUndefined()
    expect(onComplete).not.toHaveBeenCalled()
  })
})
