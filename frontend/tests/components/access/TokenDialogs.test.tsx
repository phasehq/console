import React, { act, createRef } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { ServiceAccountType } from '@/apollo/graphql'
import { CreateSCIMTokenDialog } from '@/app/[team]/access/scim/_components/SCIMTokenDialogs'
import CreateServiceAccountTokenDialog from '@/app/[team]/access/service-accounts/[account]/_components/CreateServiceAccountTokenDialog'
import { translatePage } from '@/tests/helpers/pageTranslation'

jest.mock('@/graphql/queries/scim/getSCIMTokens.gql', () => ({ GetSCIMTokens: {} }), {
  virtual: true,
})
jest.mock('@/graphql/mutations/scim/createSCIMToken.gql', () => ({ CreateSCIMTokenOp: {} }), {
  virtual: true,
})
jest.mock('@/graphql/mutations/scim/deleteSCIMToken.gql', () => ({ DeleteSCIMTokenOp: {} }), {
  virtual: true,
})
jest.mock(
  '@/graphql/queries/service-accounts/getServiceAccountTokens.gql',
  () => ({ GetServiceAccountTokens: {} }),
  { virtual: true }
)
jest.mock(
  '@/graphql/mutations/service-accounts/createServiceAccountToken.gql',
  () => ({ CreateSAToken: {} }),
  { virtual: true }
)
jest.mock(
  '@/graphql/mutations/service-accounts/createServerSideServiceAccountToken.gql',
  () => ({ CreateServerSideSAToken: {} }),
  { virtual: true }
)
jest.mock('@apollo/client', () => ({ useMutation: () => [jest.fn(), { loading: false }] }))
jest.mock('react-toastify', () => ({ toast: { error: jest.fn(), success: jest.fn() } }))
jest.mock('next/link', () => ({
  __esModule: true,
  default: (props: React.AnchorHTMLAttributes<HTMLAnchorElement>) => <a {...props} />,
}))
jest.mock('@/app/[team]/access/scim/_components/shared', () => ({
  EXPIRY_OPTIONS: [
    { label: '30 days', value: 30 },
    { label: '90 days', value: 90 },
    { label: 'No expiry', value: null },
  ],
}))
jest.mock('@/contexts/organisationContext', () => {
  const { createContext } = jest.requireActual('react')
  return { organisationContext: createContext({ activeOrganisation: { id: 'org-1' } }) }
})
jest.mock('@/contexts/keyringContext', () => {
  const { createContext } = jest.requireActual('react')
  return { KeyringContext: createContext({ keyring: null }) }
})
jest.mock('@/utils/access/permissions', () => ({ userHasPermission: () => true }))
jest.mock('@/utils/crypto', () => ({}))
jest.mock('@/utils/crypto/service-accounts', () => ({}))
jest.mock('@/components/dashboard/CliCommand', () => ({ CliCommand: () => null }))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true
// jsdom has no Web Animations; the dialog's transition asks for them.
Element.prototype.getAnimations = () => []

type DialogHandle = { openModal: () => void; closeModal: () => void }

describe('token dialogs on a page the browser has translated', () => {
  let container: HTMLDivElement
  let root: Root

  const options = () => Array.from(document.body.querySelectorAll('[role="radio"]'))
  const chosen = () =>
    options()
      .filter((option) => option.getAttribute('aria-checked') === 'true')
      .map((option) => option.textContent)
  const icons = () => options().map((option) => option.querySelectorAll('svg').length)

  const open = async (dialog: React.ReactElement, handle: React.RefObject<DialogHandle | null>) => {
    await act(async () => root.render(dialog))
    await act(async () => handle.current!.openModal())
  }
  const choose = async (label: string) => {
    const option = options().find((candidate) => candidate.textContent === label)!
    await act(async () => option.querySelector('button')!.click())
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

  // Translation replaces each label's text node, which the option's icon then can't be swapped in before
  it('picks another expiry for a SCIM token', async () => {
    const handle = createRef<DialogHandle>()
    await open(<CreateSCIMTokenDialog ref={handle} organisationId="org-1" />, handle)
    expect(chosen()).toEqual(['90 days'])

    translatePage(document.body)
    await choose('[30 days]')

    expect(chosen()).toEqual(['[30 days]'])
    expect(icons()).toEqual([1, 1, 1])
  })

  it('picks another expiry for a service account token', async () => {
    const handle = createRef<DialogHandle>()
    const account = {
      id: 'sa-1',
      name: 'deploy-bot',
      handlers: [],
    } as unknown as ServiceAccountType
    await open(<CreateServiceAccountTokenDialog ref={handle} serviceAccount={account} />, handle)
    expect(chosen()).toEqual(['Never'])

    translatePage(document.body)
    await choose('[30 days]')

    expect(chosen()).toEqual(['[30 days]'])
    expect(new Set(icons())).toEqual(new Set([1]))
  })
})
