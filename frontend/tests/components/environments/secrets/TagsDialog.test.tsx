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
const [pii, ops, payments] = [tag('pii'), tag('ops'), tag('payments')]

describe('TagsDialog', () => {
  let container: HTMLDivElement
  let root: Root
  const onChange = jest.fn()

  const render = (values: EnvTags[], keptEnvNames?: string[]) =>
    act(async () =>
      root.render(
        <TagsDialog
          secretName="API_KEY"
          values={values}
          onChange={onChange}
          keptEnvNames={keptEnvNames}
        />
      )
    )
  // The dialog renders into the page's body
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')!
  const open = () => act(async () => container.querySelector('button')!.click())
  const options = () =>
    Array.from(dialog().querySelectorAll<HTMLButtonElement>('[role="checkbox"]'))
  const option = (name: string) => options().find((b) => b.textContent!.startsWith(name))!
  const ticked = (name: string) => option(name).getAttribute('aria-checked')
  const pick = (name: string) => act(async () => option(name).click())
  const press = (text: string) =>
    act(async () =>
      Array.from(dialog().querySelectorAll('button'))
        .find((button) => button.textContent === text)!
        .click()
    )
  // The close button in the dialog's title
  const close = () => act(async () => dialog().querySelector('button')!.click())
  // Each tag listed, with the envs that have it
  const listed = () => Array.from(dialog().querySelectorAll('tr')).map((row) => row.textContent)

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

  it('edits them in one checklist where they agree, applied as it closes', async () => {
    await render(
      [
        { env: dev, tags: [pii] },
        { env: staging, tags: [pii] },
      ],
      ['QA']
    )
    await open()
    expect(ticked('pii')).toBe('true')
    expect(ticked('ops')).toBe('false')
    expect(dialog().textContent).toContain('Applies to Development and Staging. QA keeps its own.')

    await pick('ops')
    await close()
    expect(onChange).toHaveBeenCalledWith({ dev: [pii, ops], staging: [pii, ops] })
  })

  it('lists each tag with the envs that have it where they differ, and changes none', async () => {
    await render([
      { env: dev, tags: [pii, ops] },
      { env: staging, tags: [pii] },
    ])
    await open()
    expect(options()).toEqual([])
    expect(listed()).toEqual(['piiEvery environment', 'opsDevelopment'])
    expect(dialog().textContent).toContain(
      "To change one environment's tags, use its value's menu."
    )

    await press('Done')
    expect(onChange).not.toHaveBeenCalled()
  })

  it('names the envs with no tags last', async () => {
    await render([
      { env: dev, tags: [] },
      { env: staging, tags: [ops] },
    ])
    await open()
    expect(listed()).toEqual(['opsStaging', 'No tagsDevelopment'])
  })

  it('sets the same tags for all, starting from those every env has, and saves those it changes', async () => {
    await render([
      { env: dev, tags: [pii, ops] },
      { env: staging, tags: [pii] },
    ])
    await open()
    await press('Set the same tags for all')
    expect(ticked('pii')).toBe('true')
    expect(ticked('ops')).toBe('false')
    expect(dialog().textContent).toContain('Replaces the tags in Development and Staging.')

    await pick('payments')
    await press('Save')
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith({ dev: [pii, payments], staging: [pii, payments] })
  })

  it('saves only the envs whose tags changed', async () => {
    await render([
      { env: dev, tags: [pii] },
      { env: staging, tags: [] },
    ])
    await open()
    await press('Set the same tags for all')
    await pick('pii')
    await press('Save')
    expect(onChange).toHaveBeenCalledWith({ staging: [pii] })
  })

  it('changes nothing when setting them all is cancelled or the dialog closed first', async () => {
    await render([
      { env: dev, tags: [pii, ops] },
      { env: staging, tags: [pii] },
    ])
    await open()
    await press('Set the same tags for all')
    await pick('payments')
    await press('Cancel')
    expect(listed()).toEqual(['piiEvery environment', 'opsDevelopment'])

    await press('Set the same tags for all')
    expect(ticked('payments')).toBe('false')
    await pick('payments')
    await close()
    expect(onChange).not.toHaveBeenCalled()
  })

  it('opens on the tags as they are now, not as they were when it first rendered', async () => {
    await render([{ env: staging, tags: [] }])
    await render([{ env: staging, tags: [ops] }])
    await open()
    expect(ticked('ops')).toBe('true')
    await press('Done')
    expect(onChange).not.toHaveBeenCalled()
  })
})
