import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { ApiSecretTypeChoices, EnvironmentType, SecretTagType, SecretType } from '@/apollo/graphql'

// The cell's dialogs load GraphQL documents; none of them opens here
jest.mock('@/components/environments/secrets/HistoryDialog', () => ({ HistoryDialog: () => null }))
jest.mock('@/components/environments/secrets/OverrideDialog', () => ({
  OverrideDialog: () => null,
}))
jest.mock('@/components/environments/secrets/ShareSecretDialog', () => ({
  ShareSecretDialog: () => null,
}))
const mockTagsDialog = jest.fn()
jest.mock('@/components/environments/secrets/TagsDialog', () => ({
  TagsDialog: (props: unknown) => {
    mockTagsDialog(props)
    return null
  },
}))
const mockAutocompleteOptions = jest.fn()
jest.mock('@/hooks/useSecretReferenceAutocomplete', () => ({
  useSecretReferenceAutocomplete: (options: unknown) => {
    mockAutocompleteOptions(options)
    return {
      suggestions: [],
      activeIndex: 0,
      isOpen: false,
      handleChange: () => {},
      handleKeyDown: () => {},
      handleSelect: () => {},
      handleBlur: () => {},
      handleFocus: () => {},
      acceptSuggestion: () => {},
      navigateToSuggestion: () => {},
    }
  },
}))

import {
  EnvValueCell,
  EnvValueCellProps,
  focusNextGridField,
} from '@/app/[team]/apps/[app]/_components/EnvValueCell'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = { id: 'staging', name: 'Staging' } as EnvironmentType
const saved = (value: string, type = ApiSecretTypeChoices.Secret) =>
  ({
    id: 's1',
    key: 'TOKEN',
    value,
    comment: '',
    tags: [],
    path: '/',
    type,
  }) as unknown as SecretType

describe('EnvValueCell', () => {
  let container: HTMLDivElement
  let root: Root
  const logReads = jest.fn()
  const updateType = jest.fn()
  const updateTags = jest.fn()
  const updateComment = jest.fn()

  /** The cell with `client` on screen and `server` as its saved copy */
  const cell = (
    client: SecretType | null,
    server: SecretType | null,
    props: Partial<EnvValueCellProps> = {}
  ) => (
    <EnvValueCell
      rowId="row-1"
      entry={{ env, secret: client }}
      serverEntry={{ env, secret: server }}
      rowKey="TOKEN"
      keyIsStagedForDelete={false}
      sameAsProd={null}
      inRotatingGroup={false}
      envRevealed={false}
      revealOnHover={false}
      highlighted={false}
      canUpdateSecrets
      canDeleteSecrets
      canCreateLockbox
      updateValue={() => {}}
      updateType={updateType}
      updateTags={updateTags}
      updateComment={updateComment}
      addValue={() => {}}
      deleteValue={() => {}}
      logReads={logReads}
      {...props}
    />
  )
  const render = (...args: Parameters<typeof cell>) => act(async () => root.render(cell(...args)))
  const field = () => container.querySelector('textarea')!
  const masked = () => field().classList.contains('text-security-disc')

  beforeEach(() => {
    logReads.mockClear()
    updateType.mockClear()
    updateTags.mockClear()
    updateComment.mockClear()
    mockTagsDialog.mockClear()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
  })

  it('tells the reference dropdown which environment and folder the value is in', async () => {
    const inFolder = { ...saved('s3cret'), path: '/Payments' } as SecretType
    await render(inFolder, inFolder)
    expect(mockAutocompleteOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ currentSecretKey: 'TOKEN', envId: 'staging', path: '/Payments' })
    )
  })

  describe("the value's type", () => {
    // In the cell's menu, which renders into the page's body
    const typeButton = (label: string) =>
      document.querySelector<HTMLButtonElement>(`button[title="Change secret type to ${label}"]`)
    // Its buttons mount once the cell is pointed at; the type is in the menu ⋯ opens
    const openMenu = async () => {
      await act(async () => {
        container
          .querySelector('.group\\/cell')!
          .dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      })
      await act(async () =>
        container.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!.click()
      )
    }

    it('is set for this env alone, from its menu', async () => {
      await render(saved('s3cret'), saved('s3cret'))
      await openMenu()
      await act(async () => typeButton('Config')!.click())
      expect(updateType).toHaveBeenCalledWith('row-1', 'staging', ApiSecretTypeChoices.Config)
    })

    it('can be changed on a sealed value until it is deployed', async () => {
      const sealed = saved('s3cret', ApiSecretTypeChoices.Sealed)
      await render(sealed, saved('s3cret'))
      await openMenu()
      expect(typeButton('Secret')).not.toBeNull()

      // Once saved, sealed it stays
      await render(sealed, sealed)
      expect(typeButton('Secret')).toBeNull()
      expect(typeButton('Config')).toBeNull()
    })

    it('tints the value as changed when only its type is', async () => {
      const tinted = () =>
        field().className.includes('text-amber') &&
        container.querySelector('[class*="bg-amber-400"]') !== null
      await render(saved('s3cret'), saved('s3cret'))
      expect(tinted()).toBe(false)

      await render(saved('s3cret', ApiSecretTypeChoices.Config), saved('s3cret'))
      expect(tinted()).toBe(true)

      // Back to the saved type: nothing left to deploy
      await render(saved('s3cret'), saved('s3cret'))
      expect(tinted()).toBe(false)
    })

    it('has no toggle without permission to edit the value', async () => {
      await render(saved('s3cret'), saved('s3cret'), { canUpdateSecrets: false })
      await openMenu()
      // The menu is open, without the toggle
      expect(container.querySelector('button[title="Reveal value"]')).not.toBeNull()
      expect(typeButton('Config')).toBeNull()
    })
  })

  describe("the value's tags and comment", () => {
    const pii = { id: 'pii', name: 'pii', color: '#888' } as SecretTagType
    const openMenu = async () => {
      await act(async () => {
        container
          .querySelector('.group\\/cell')!
          .dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      })
      await act(async () =>
        container.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!.click()
      )
    }
    // In the menu, which renders into the page's body, as does the dialog it opens
    const commentItem = () =>
      document.querySelector<HTMLButtonElement>(
        '[role="menu"] button[title="Update TOKEN comment"]'
      )

    it("are this env's own, set from its menu", async () => {
      await render(saved('s3cret'), saved('s3cret'))
      await openMenu()

      expect(mockTagsDialog).toHaveBeenLastCalledWith(
        expect.objectContaining({ values: [{ env, tags: [] }], disabled: false })
      )
      await act(async () => mockTagsDialog.mock.lastCall[0].onChange({ staging: [pii] }))
      expect(updateTags).toHaveBeenCalledWith('row-1', { staging: [pii] })

      await act(async () => commentItem()!.click())
      const comment = document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(
          comment,
          'Rotate monthly'
        )
        comment.dispatchEvent(new Event('input', { bubbles: true }))
      })
      await act(async () =>
        Array.from(document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button'))
          .find((button) => button.textContent === 'Done')!
          .click()
      )
      expect(updateComment).toHaveBeenCalledWith('row-1', { staging: 'Rotate monthly' })
    })

    it('tint the value as changed when only they are', async () => {
      const tinted = () => field().className.includes('text-amber')
      await render({ ...saved('s3cret'), comment: 'Rotate monthly' }, saved('s3cret'))
      expect(tinted()).toBe(true)
      await render({ ...saved('s3cret'), tags: [pii] }, saved('s3cret'))
      expect(tinted()).toBe(true)
      await render(saved('s3cret'), saved('s3cret'))
      expect(tinted()).toBe(false)
    })

    it('can be read, not changed, without permission to edit', async () => {
      await render(saved('s3cret'), saved('s3cret'), { canUpdateSecrets: false })
      await openMenu()
      expect(mockTagsDialog).toHaveBeenLastCalledWith(expect.objectContaining({ disabled: true }))
      await act(async () => commentItem()!.click())
      expect(document.querySelector('[role="dialog"] textarea')!.hasAttribute('disabled')).toBe(
        true
      )
    })
  })

  describe('its ⋯ menu', () => {
    const menuItem = (label: string) =>
      Array.from(document.querySelectorAll('[role="menuitem"]')).find(
        (item) => item.textContent === label
      )
    const more = () => container.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!

    it("leaves out reveal and copy while the cell's own buttons show them", async () => {
      await render(saved('s3cret'), saved('s3cret'))
      await act(async () => {
        container
          .querySelector('.group\\/cell')!
          .dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      })
      // A cell wide enough shows them: jsdom lays nothing out, so their boxes are made up
      const shown = container.querySelector('button[title="Reveal value"]')!.parentElement!
      const boxes = jest
        .spyOn(shown, 'getClientRects')
        .mockReturnValue([{}] as unknown as DOMRectList)
      await act(async () => more().click())
      expect(menuItem('Reveal value')).toBeUndefined()
      expect(menuItem('Copy value')).toBeUndefined()
      await act(async () => more().click())

      // Too narrow for them: the menu has them
      boxes.mockRestore()
      await act(async () => more().click())
      expect(menuItem('Reveal value')).toBeDefined()
      expect(menuItem('Copy value')).toBeDefined()
    })
  })

  describe('when a value saved elsewhere arrives', () => {
    it('masks it in a cell that had no value', async () => {
      await render(null, null)
      await render(saved('s3cret'), saved('s3cret'))

      expect(field().value).toBe('s3cret')
      expect(masked()).toBe(true)
      expect(logReads).not.toHaveBeenCalled()
    })

    it('has it masked by the time the browser can paint it', async () => {
      await render(null, null)
      // The first change to the page that puts the value in it, seen as the browser would see
      // it: after the commit, before anything scheduled for later (a passive effect)
      const firstSeen = new Promise<boolean>((resolve) => {
        const observer = new MutationObserver(() => {
          if (!container.querySelector('textarea')?.value) return
          observer.disconnect()
          resolve(masked())
        })
        observer.observe(container, { subtree: true, childList: true, attributes: true })
      })
      // Outside act, which would run every effect before this test could look
      const environment = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
      environment.IS_REACT_ACT_ENVIRONMENT = false
      try {
        root.render(cell(saved('s3cret'), saved('s3cret')))
        expect(await firstSeen).toBe(true)
      } finally {
        environment.IS_REACT_ACT_ENVIRONMENT = true
      }
    })

    it('masks it in a cell whose saved value was blank', async () => {
      await render(saved(''), saved(''))
      expect(masked()).toBe(false)

      await render(saved('s3cret'), saved('s3cret'))
      expect(masked()).toBe(true)
      expect(logReads).not.toHaveBeenCalled()
    })

    it('shows it where the env is revealed, and logs that read', async () => {
      await render(null, null, { envRevealed: true })
      await render(saved('s3cret'), saved('s3cret'), { envRevealed: true })

      expect(masked()).toBe(false)
      expect(logReads).toHaveBeenCalledWith(['s1'])
    })

    it('shows a config value, as a fresh load would', async () => {
      await render(null, null)
      await render(
        saved('info', ApiSecretTypeChoices.Config),
        saved('info', ApiSecretTypeChoices.Config)
      )

      expect(masked()).toBe(false)
    })

    it('leaves an unsaved edit on screen, and masks once the saved value is what shows', async () => {
      await render(saved(''), saved(''))
      await render(saved('typed here'), saved(''))
      await render(saved('typed here'), saved('from a teammate'))
      expect(masked()).toBe(false)

      await render(saved('from a teammate'), saved('from a teammate'))
      expect(masked()).toBe(true)
    })
  })

  describe('when a value typed into a blank cell is deployed', () => {
    it('masks it, as a new value is masked', async () => {
      await render(saved(''), saved(''))
      await render(saved('typed here'), saved(''))
      expect(masked()).toBe(false)

      await render(saved('typed here'), saved('typed here'))
      expect(masked()).toBe(true)
    })

    it('keeps it on screen where the env is revealed, without logging a read of it', async () => {
      await render(saved(''), saved(''), { envRevealed: true })
      await render(saved('typed here'), saved(''), { envRevealed: true })
      await render(saved('typed here'), saved('typed here'), { envRevealed: true })

      expect(masked()).toBe(false)
      expect(logReads).not.toHaveBeenCalled()
    })
  })

  describe('a value added to a missing cell', () => {
    const deleteValue = jest.fn()
    /** The missing cell, holding the value "Add value" adds until it's taken away again */
    const Adding = () => {
      const [secret, setSecret] = React.useState<SecretType | null>(null)
      return cell(secret, null, {
        addValue: () => setSecret({ ...saved(''), id: 'new' } as SecretType),
        deleteValue: (...args) => {
          deleteValue(...args)
          setSecret(null)
        },
        updateValue: (_row, _env, value) =>
          setSecret((current) => current && ({ ...current, value } as SecretType)),
      })
    }
    const pressOn = (target: EventTarget) =>
      act(async () => {
        target.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true }))
      })
    const add = async () => {
      await act(async () => root.render(<Adding />))
      await act(async () =>
        container.querySelector<HTMLButtonElement>('button[aria-label="Add value"]')!.click()
      )
      expect(container.querySelector('textarea')).not.toBeNull()
    }
    const type = (text: string) =>
      act(async () => {
        const textarea = field()
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(
          textarea,
          text
        )
        textarea.dispatchEvent(new Event('input', { bubbles: true }))
      })

    beforeEach(() => deleteValue.mockClear())

    it('goes again, left untouched, once a press lands elsewhere', async () => {
      await add()
      await pressOn(document.body)
      expect(deleteValue).toHaveBeenCalledWith('row-1', env)
      expect(container.querySelector('textarea')).toBeNull()
    })

    it('stays while the presses are on its own cell', async () => {
      await add()
      await pressOn(field())
      expect(deleteValue).not.toHaveBeenCalled()
    })

    it('stays while the presses are in a dialog its menu opened', async () => {
      await add()
      await act(async () =>
        container.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!.click()
      )
      await act(async () =>
        document
          .querySelector<HTMLButtonElement>('[role="menu"] button[title="Update TOKEN comment"]')!
          .click()
      )
      await pressOn(document.querySelector('[role="dialog"] textarea')!)
      expect(deleteValue).not.toHaveBeenCalled()
    })

    it('stays once something is typed, even if it is then cleared', async () => {
      await add()
      await type('x')
      await type('')
      await pressOn(document.body)
      expect(deleteValue).not.toHaveBeenCalled()
    })

    it('goes again, left untouched, once the focus moves on', async () => {
      const elsewhere = document.createElement('input')
      document.body.appendChild(elsewhere)
      await add()
      await act(async () => field().focus())
      await act(async () => elsewhere.focus())
      expect(deleteValue).toHaveBeenCalledTimes(1)
      elsewhere.remove()
    })
  })
})

describe('focusNextGridField', () => {
  const scrolledIntoView: Element[] = []
  const realScrollIntoView = Element.prototype.scrollIntoView
  let scroller: HTMLElement
  const field = (label: string) => document.querySelector<HTMLElement>(`[aria-label="${label}"]`)!

  beforeAll(() => {
    // jsdom has no layout: note which element was scrolled to
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolledIntoView.push(this)
    }
  })

  afterAll(() => {
    Element.prototype.scrollIntoView = realScrollIntoView
  })

  beforeEach(() => {
    scrolledIntoView.length = 0
    document.body.innerHTML = `
      <div id="scroller">
        <table><tbody>
          <tr><td><input aria-label="KEY_A" /></td><td><textarea aria-label="A dev"></textarea></td><td><textarea aria-label="A prod"></textarea></td></tr>
          <tr><td>a folder</td><td></td><td></td></tr>
          <tr><td><input aria-label="KEY_B" /></td><td><textarea aria-label="B dev"></textarea></td><td><textarea disabled aria-label="B prod"></textarea></td></tr>
        </tbody></table>
      </div>`
    scroller = document.getElementById('scroller')!
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('moves along the row, from the key to each value', () => {
    expect(focusNextGridField(field('KEY_A'))).toBe(true)
    expect(document.activeElement).toBe(field('A dev'))
    expect(scrolledIntoView).toEqual([])
  })

  it('goes on to the next row with fields, back at its start', () => {
    scroller.scrollLeft = 600
    expect(focusNextGridField(field('A prod'))).toBe(true)
    expect(document.activeElement).toBe(field('KEY_B'))
    expect(scroller.scrollLeft).toBe(0)
    expect(scrolledIntoView).toEqual([field('KEY_B').closest('tr')])
  })

  it('leaves the last field to the browser', () => {
    expect(focusNextGridField(field('B dev'))).toBe(false)
  })
})
