import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { EnvironmentType } from '@/apollo/graphql'
import { CommentDialog, EnvComment } from '@/components/environments/secrets/CommentDialog'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const dev = { id: 'dev', name: 'Development' } as EnvironmentType
const staging = { id: 'staging', name: 'Staging' } as EnvironmentType
const prod = { id: 'prod', name: 'Production' } as EnvironmentType
const qa = { id: 'qa', name: 'QA' } as EnvironmentType

describe('CommentDialog', () => {
  let container: HTMLDivElement
  let root: Root
  const onChange = jest.fn()

  const render = (values: EnvComment[], props: Partial<Parameters<typeof CommentDialog>[0]> = {}) =>
    act(async () =>
      root.render(
        <CommentDialog
          secretName="API_KEY"
          values={values}
          onChange={onChange}
          userCanUpdateSecrets
          {...props}
        />
      )
    )
  // The dialog renders into the page's body
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')!
  const open = () => act(async () => container.querySelector('button')!.click())
  const fields = () => Array.from(dialog().querySelectorAll('textarea'))
  const button = (text: string) =>
    Array.from(dialog().querySelectorAll('button')).find((b) => b.textContent === text)
  const press = (text: string) => act(async () => button(text)!.click())
  const type = (field: HTMLTextAreaElement, text: string) =>
    act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(
        field,
        text
      )
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })
  // Each comment listed, with the envs that have it
  const listed = () => Array.from(dialog().querySelectorAll('li')).map((item) => item.textContent)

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

  it('opens on the comment as it is now, not as it was when it first rendered', async () => {
    await render([{ env: staging, comment: '' }])
    // Written since, in another menu, or shown as the env changed
    await render([{ env: staging, comment: 'Rotate monthly' }])
    await open()
    expect(fields().map((field) => field.value)).toEqual(['Rotate monthly'])
  })

  it('edits them in one box where they agree, and names the envs that keep their own', async () => {
    await render(
      [
        { env: dev, comment: 'Rotate monthly' },
        { env: staging, comment: 'Rotate monthly' },
      ],
      { keptEnvNames: ['QA'] }
    )
    await open()
    expect(dialog().textContent).toContain('Applies to Development and Staging. QA keeps its own.')

    await type(fields()[0], 'Rotate weekly')
    await press('Done')
    expect(onChange).toHaveBeenCalledWith({ dev: 'Rotate weekly', staging: 'Rotate weekly' })
  })

  it('lists each comment once with the envs that have it where they differ, and changes none', async () => {
    await render([
      { env: dev, comment: '' },
      { env: staging, comment: 'Rotate monthly' },
      { env: prod, comment: 'Rotate monthly' },
      { env: qa, comment: 'Test data only' },
    ])
    await open()
    expect(fields()).toEqual([])
    // The most used first, none last
    expect(listed()).toEqual([
      'Rotate monthlyStagingProduction',
      'Test data onlyQA',
      'No commentDevelopment',
    ])
    expect(dialog().textContent).toContain(
      "To change one environment's comment, use its value's menu."
    )

    await press('Done')
    expect(onChange).not.toHaveBeenCalled()
  })

  it('writes one comment for all, starting from the one most have, and saves those it changes', async () => {
    await render([
      { env: dev, comment: '' },
      { env: staging, comment: 'Rotate monthly' },
      { env: prod, comment: 'Rotate monthly' },
      { env: qa, comment: 'Test data only' },
    ])
    await open()
    await press('Write one for all')
    expect(fields().map((field) => field.value)).toEqual(['Rotate monthly'])
    expect(dialog().textContent).toContain('Replaces the comment in all 4 environments.')

    await press('Save')
    expect(onChange).toHaveBeenCalledWith({ dev: 'Rotate monthly', qa: 'Rotate monthly' })
  })

  it('goes back to the list, changing nothing, when writing one for all is cancelled', async () => {
    await render(
      [
        { env: dev, comment: 'Local only' },
        { env: staging, comment: 'Rotate monthly' },
      ],
      { keptEnvNames: ['QA'] }
    )
    await open()
    await press('Write one for all')
    expect(dialog().textContent).toContain(
      'Replaces the comment in Development and Staging. QA keeps its own.'
    )
    await type(fields()[0], 'Rotate weekly')
    await press('Cancel')
    expect(fields()).toEqual([])
    expect(listed()).toEqual(['Local onlyDevelopment', 'Rotate monthlyStaging'])

    await press('Done')
    expect(onChange).not.toHaveBeenCalled()
  })

  it('shows them read-only without permission to edit', async () => {
    await render([{ env: staging, comment: 'Rotate monthly' }], { userCanUpdateSecrets: false })
    await open()
    expect(fields().map((field) => [field.value, field.disabled])).toEqual([
      ['Rotate monthly', true],
    ])
    await press('Done')

    await render(
      [
        { env: dev, comment: 'Local only' },
        { env: staging, comment: 'Rotate monthly' },
      ],
      { userCanUpdateSecrets: false }
    )
    await open()
    expect(listed()).toEqual(['Local onlyDevelopment', 'Rotate monthlyStaging'])
    expect(button('Write one for all')).toBeUndefined()
    expect(dialog().textContent).not.toContain("use its value's menu")
    await press('Done')
    expect(onChange).not.toHaveBeenCalled()
  })
})
