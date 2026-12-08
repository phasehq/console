import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { EnvironmentType, SecretTagType } from '@/apollo/graphql'

jest.mock(
  '@/graphql/queries/secrets/getSecretTags.gql',
  () => ({ GetSecretTags: 'GetSecretTags' }),
  { virtual: true }
)
jest.mock(
  '@/graphql/mutations/environments/createSecretTag.gql',
  () => ({ CreateNewSecretTag: 'CreateNewSecretTag' }),
  { virtual: true }
)
jest.mock('@apollo/client', () => {
  const secretTags = ['pii', 'ops', 'payments'].map((id) => ({ id, name: id, color: '#888' }))
  return {
    useLazyQuery: () => [jest.fn(), { data: { secretTags } }],
    useMutation: () => [jest.fn(), { loading: false }],
  }
})
jest.mock('@/contexts/organisationContext', () => {
  const { createContext } = jest.requireActual('react')
  return { organisationContext: createContext({ activeOrganisation: { id: 'org-1' } }) }
})

import { EnvTags, TagsDialog } from '@/components/environments/secrets/TagsDialog'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const dev = { id: 'dev', name: 'Development' } as EnvironmentType
const staging = { id: 'staging', name: 'Staging' } as EnvironmentType
const tag = (id: string) => ({ id, name: id, color: '#888' }) as SecretTagType
const [pii, ops] = [tag('pii'), tag('ops')]

describe('TagsDialog', () => {
  let container: HTMLDivElement
  let root: Root
  const onChange = jest.fn()

  const render = (values: EnvTags[]) =>
    act(async () =>
      root.render(<TagsDialog secretName="API_KEY" values={values} onChange={onChange} />)
    )
  // The dialog renders into the page's body
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')!
  const open = () => act(async () => container.querySelector('button')!.click())
  const option = (name: string) =>
    Array.from(dialog().querySelectorAll<HTMLButtonElement>('[role="checkbox"]')).find((button) =>
      button.textContent!.startsWith(name)
    )!
  const ticked = (name: string) => option(name).getAttribute('aria-checked')
  const pick = (name: string) => act(async () => option(name).click())
  const done = () =>
    act(async () =>
      Array.from(dialog().querySelectorAll('button'))
        .find((button) => button.textContent === 'Done')!
        .click()
    )

  beforeEach(() => {
    onChange.mockClear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('ticks a tag every env has, and marks one only some have with the envs that do', async () => {
    await render([
      { env: dev, tags: [pii, ops] },
      { env: staging, tags: [pii] },
    ])
    await open()
    expect(ticked('pii')).toBe('true')
    expect(ticked('ops')).toBe('mixed')
    expect(ticked('payments')).toBe('false')
    expect(option('ops').textContent).toContain('Development')
  })

  it('adds a tag to every env or takes it off every env, leaving their other tags be', async () => {
    await render([
      { env: dev, tags: [pii, ops] },
      { env: staging, tags: [pii] },
    ])
    await open()
    await pick('ops')
    expect(ticked('ops')).toBe('true')
    await pick('pii')
    expect(ticked('pii')).toBe('false')

    await done()
    expect(onChange).toHaveBeenCalledWith({ dev: [ops], staging: [ops] })
  })

  it('saves only the envs whose tags changed', async () => {
    await render([
      { env: dev, tags: [pii] },
      { env: staging, tags: [] },
    ])
    await open()
    await pick('pii')
    await done()
    expect(onChange).toHaveBeenCalledWith({ staging: [pii] })
  })

  it('opens on the tags as they are now, not as they were when it first rendered', async () => {
    await render([{ env: staging, tags: [] }])
    await render([{ env: staging, tags: [ops] }])
    await open()
    expect(ticked('ops')).toBe('true')
    await done()
    expect(onChange).not.toHaveBeenCalled()
  })
})
