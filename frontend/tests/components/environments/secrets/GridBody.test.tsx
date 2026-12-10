import { act } from 'react'
import { createRoot, Root } from 'react-dom/client'

import { GridBody, ROW_EASE_MS } from '@/app/[team]/apps/[app]/_components/GridBody'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

type Options = { envs: string; jumpTo?: string | null; columns?: number }

describe('GridBody', () => {
  let container: HTMLDivElement
  let root: Root
  const animate = jest.fn()

  /** A key's row: its key in a field, then a cell per env and the trailing one */
  const row = (key: string, columns: number, id = key) => (
    <tr key={id}>
      <td>
        <input defaultValue={key} />
      </td>
      {Array.from({ length: columns }, (_, at) => (
        <td key={at}>
          <div>value</div>
        </td>
      ))}
      <td />
    </tr>
  )
  const render = (keys: string[], { envs, jumpTo = null, columns = 1 }: Options) =>
    act(async () =>
      root.render(
        <table>
          <thead>
            <tr>
              <th />
              {Array.from({ length: columns }, (_, at) => (
                <th key={at} />
              ))}
              <th />
            </tr>
          </thead>
          <GridBody envs={envs} jumpTo={jumpTo}>
            {keys.map((key) => row(key, columns))}
          </GridBody>
        </table>
      )
    )
  const rows = () => [...container.querySelectorAll<HTMLTableRowElement>('tbody > tr')]
  const keyOf = (tr: HTMLTableRowElement) => tr.querySelector('input')!.value
  /** The rows in the body, those that are closing marked with a ~ */
  const shown = () => rows().map((tr) => (tr.hasAttribute('inert') ? `~${keyOf(tr)}` : keyOf(tr)))
  /** The rows that were eased, by the way they went */
  const eased = (direction: 'normal' | 'reverse') => [
    ...new Set(
      animate.mock.contexts
        .filter((_, at) => animate.mock.calls[at][1].direction === direction)
        .map((content: Element) => keyOf(content.closest('tr')!))
    ),
  ]

  beforeEach(() => {
    jest.useFakeTimers()
    animate.mockClear()
    // jsdom has no Web Animations
    Element.prototype.animate = animate
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.useRealTimers()
    delete (Element.prototype as { animate?: unknown }).animate
  })

  it('opens the rows a switch adds, and closes those it takes away where they stood', async () => {
    await render(['A', 'X', 'B'], { envs: 'dev' })
    await render(['A', 'B', 'Y'], { envs: 'prod' })

    expect(shown()).toEqual(['A', '~X', 'B', 'Y'])
    expect(eased('reverse')).toEqual(['X'])
    expect(eased('normal')).toEqual(['Y'])
    // What the key's and the value's cells hold opens or closes with its row, and each of the
    // closing row's three cells loses its line
    expect(animate).toHaveBeenCalledTimes(7)

    act(() => jest.advanceTimersByTime(ROW_EASE_MS))
    expect(shown()).toEqual(['A', 'B', 'Y'])
  })

  it('leaves rows alone when the envs have not changed', async () => {
    await render(['A', 'X', 'B'], { envs: 'dev' })
    // A search, a deploy or a poll
    await render(['A', 'B', 'Y'], { envs: 'dev' })
    expect(shown()).toEqual(['A', 'B', 'Y'])
    expect(animate).not.toHaveBeenCalled()

    // ...and those changes are not taken for the next switch's
    await render(['A', 'B', 'Y'], { envs: 'prod' })
    expect(shown()).toEqual(['A', 'B', 'Y'])
    expect(animate).not.toHaveBeenCalled()
  })

  it('moves nothing under a jump to a secret', async () => {
    await render(['A', 'X'], { envs: 'dev' })
    await render(['A', 'Y'], { envs: 'prod', jumpTo: 'secret-1' })
    expect(shown()).toEqual(['A', 'Y'])
    expect(animate).not.toHaveBeenCalled()

    // The jump stays in the address: a later switch is eased again
    await render(['A', 'X'], { envs: 'dev', jumpTo: 'secret-1' })
    expect(shown()).toEqual(['A', '~Y', 'X'])
  })

  it('takes a row that another of its name replaces for the same row', async () => {
    await render(['A', 'X'], { envs: 'dev' })
    // A rotation's key: in a group of its own in each env, so React mounts it anew
    await act(async () =>
      root.render(
        <table>
          <thead>
            <tr>
              <th />
              <th />
              <th />
            </tr>
          </thead>
          <GridBody envs="prod" jumpTo={null}>
            {[row('A', 1), row('X', 1, 'X-in-prod')]}
          </GridBody>
        </table>
      )
    )
    expect(shown()).toEqual(['A', 'X'])
    expect(animate).not.toHaveBeenCalled()
  })

  it('does not put back a row from before a column came or went', async () => {
    await render(['A', 'X'], { envs: 'dev,prod', columns: 2 })
    await render(['A', 'Y'], { envs: 'prod', columns: 1 })
    expect(shown()).toEqual(['A', 'Y'])
    expect(eased('normal')).toEqual(['Y'])
  })

  it('leaves React free to change the rows while some are closing', async () => {
    await render(['A', 'X', 'B'], { envs: 'dev' })
    await render(['A', 'B'], { envs: 'prod' })
    expect(shown()).toEqual(['A', '~X', 'B'])

    // A poll adds a key at the top and one at the end, and drops another, mid-close
    await render(['N', 'B', 'C'], { envs: 'prod' })
    expect(shown().filter((key) => !key.startsWith('~'))).toEqual(['N', 'B', 'C'])

    act(() => jest.advanceTimersByTime(ROW_EASE_MS))
    expect(shown()).toEqual(['N', 'B', 'C'])
    await render(['B'], { envs: 'prod' })
    expect(shown()).toEqual(['B'])
  })
})
