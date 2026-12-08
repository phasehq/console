import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { EnvironmentType } from '@/apollo/graphql'
import { CommentDialog, EnvComment } from '@/components/environments/secrets/CommentDialog'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const dev = { id: 'dev', name: 'Development' } as EnvironmentType
const staging = { id: 'staging', name: 'Staging' } as EnvironmentType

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
  const fieldFor = (env: EnvironmentType) =>
    dialog().querySelector<HTMLTextAreaElement>(`textarea[aria-label="${env.name} comment"]`)!
  const sameSwitch = () => dialog().querySelector<HTMLButtonElement>('[role="switch"]')
  const done = () =>
    act(async () =>
      Array.from(dialog().querySelectorAll('button'))
        .find((button) => button.textContent === 'Done')!
        .click()
    )
  const type = (field: HTMLTextAreaElement, text: string) =>
    act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(
        field,
        text
      )
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })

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

  it("shows each env's comment where they differ, and saves only those changed", async () => {
    await render([
      { env: dev, comment: '' },
      { env: staging, comment: 'Rotate monthly' },
    ])
    await open()
    expect(sameSwitch()!.getAttribute('aria-checked')).toBe('false')
    expect(fieldFor(dev).value).toBe('')
    expect(fieldFor(staging).value).toBe('Rotate monthly')

    await type(fieldFor(dev), 'Local only')
    await done()
    expect(onChange).toHaveBeenCalledWith({ dev: 'Local only' })
  })

  it('gives every env one comment once they are made the same', async () => {
    await render([
      { env: dev, comment: '' },
      { env: staging, comment: 'Rotate monthly' },
    ])
    await open()
    await act(async () => sameSwitch()!.click())

    // One box, starting from the comment written
    expect(fields().map((field) => field.value)).toEqual(['Rotate monthly'])
    expect(dialog().textContent).toContain(
      'Applies to Development and Staging, in place of their own comments.'
    )
    await done()
    expect(onChange).toHaveBeenCalledWith({ dev: 'Rotate monthly' })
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
    expect(sameSwitch()!.getAttribute('aria-checked')).toBe('true')
    expect(dialog().textContent).toContain('Applies to Development and Staging. QA keeps its own.')

    await type(fields()[0], 'Rotate weekly')
    await done()
    expect(onChange).toHaveBeenCalledWith({ dev: 'Rotate weekly', staging: 'Rotate weekly' })
  })

  it('shows them read-only without permission to edit', async () => {
    await render(
      [
        { env: dev, comment: 'Local only' },
        { env: staging, comment: 'Rotate monthly' },
      ],
      { userCanUpdateSecrets: false }
    )
    await open()
    expect(sameSwitch()).toBeNull()
    expect(fields().map((field) => [field.value, field.disabled])).toEqual([
      ['Local only', true],
      ['Rotate monthly', true],
    ])
    await done()
    expect(onChange).not.toHaveBeenCalled()
  })
})
