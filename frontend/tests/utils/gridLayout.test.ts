import { DeletedEnvironmentType, EnvironmentType } from '@/apollo/graphql'
import {
  GridColumn,
  canMoveColumn,
  columnsSignature,
  gridLayout,
  rowGutterRem,
  withDeletedColumns,
} from '@/app/[team]/apps/[app]/_components/gridColumns'

const base = {
  slimCount: 0,
  viewportWidth: 1440,
  rootFontPx: 16,
  longestKeyChars: 12,
  longestFolderChars: 0,
  maxRowDepth: 0,
  maxTagCount: 0,
  // Not a real gutter width (those are multiples of 0.45): it keeps the widths below round
  gutterRem: 1.5,
  customWidthsPx: [] as number[],
  trailingRem: 2.75,
}

describe('gridLayout', () => {
  it('keeps the single-env proportions with one env checked', () => {
    const layout = gridLayout({ ...base, checkedCount: 1 })
    expect(layout.keyColumnWidth).toBe('33.333%')
    // The key's third still holds the key column's floor: 3 × 15.125rem
    expect(layout.tableMinWidth).toBe('46rem')
  })

  it('fits the key column to the longest key with several envs checked', () => {
    // 3.75rem chrome + 1.5rem gutter + 40 chars × 0.75rem × 0.625 = 24rem = 384px
    const layout = gridLayout({ ...base, checkedCount: 3, longestKeyChars: 40 })
    expect(layout.keyColumnWidth).toBe('384px')
    // From xl up every env column keeps 24rem, plus the trailing column
    expect(layout.tableMinWidth).toBe('calc(384px + 74.75rem)')
  })

  it('narrows env columns below xl', () => {
    const layout = gridLayout({ ...base, checkedCount: 3, viewportWidth: 1200 })
    expect(layout.tableMinWidth).toBe('calc(248px + 53.75rem)')
  })

  it("never goes below the room the key's buttons need", () => {
    // 1.625rem inset + 1.5rem gutter + 12rem = 242px → 248px
    expect(gridLayout({ ...base, checkedCount: 4, longestKeyChars: 4 }).keyColumnWidth).toBe(
      '248px'
    )
    // Wider at 2xl, where keys are set larger
    expect(
      gridLayout({ ...base, checkedCount: 4, longestKeyChars: 4, viewportWidth: 1600 }).keyColumnWidth
    ).toBe('264px')
  })

  it("widens for the shown rows' tag dots and folder indent", () => {
    // + 0.25rem + 4 dots × 0.5625rem + 2 levels × 1rem = 19.625rem = 314px → 320px
    expect(
      gridLayout({ ...base, checkedCount: 3, maxTagCount: 4, maxRowDepth: 2 }).keyColumnWidth
    ).toBe('320px')
    // More than four tags add a "+N" instead of more dots
    expect(gridLayout({ ...base, checkedCount: 3, maxTagCount: 9 }).keyColumnWidth).toBe('296px')
  })

  it("lets the key's floor win over the 40% cap on desktop, but not on phones", () => {
    const deep = { ...base, checkedCount: 3, maxTagCount: 6, maxRowDepth: 3 }
    // 21.375rem = 342px, over 40% of 800px
    expect(gridLayout({ ...deep, viewportWidth: 800 }).keyColumnWidth).toBe('344px')
    // Below md the cap holds
    expect(gridLayout({ ...deep, viewportWidth: 700 }).keyColumnWidth).toBe(
      'min(280px, 100cqw - 10rem)'
    )
    expect(gridLayout({ ...deep, viewportWidth: 390 }).keyColumnWidth).toBe(
      'min(160px, 100cqw - 10rem)'
    )
  })

  it('caps very long keys at 30rem or 40% of the viewport', () => {
    expect(gridLayout({ ...base, checkedCount: 3, longestKeyChars: 200 }).keyColumnWidth).toBe('480px')
    expect(
      gridLayout({ ...base, checkedCount: 3, longestKeyChars: 200, viewportWidth: 1000 })
        .keyColumnWidth
    ).toBe('400px')
  })

  it('lets a long folder name widen the column', () => {
    // 3.25rem chrome + 32 chars × 0.75rem × 0.6 = 17.65rem ≈ 282px → 288px in 8px steps
    expect(
      gridLayout({ ...base, checkedCount: 2, longestKeyChars: 8, longestFolderChars: 32 })
        .keyColumnWidth
    ).toBe('288px')
  })

  it('sizes from content on phones too, even with one env checked', () => {
    const layout = gridLayout({ ...base, checkedCount: 1, viewportWidth: 390 })
    expect(layout.keyColumnWidth).toBe('min(160px, 100cqw - 10rem)')
    // The env takes the rest of the screen; there's no trailing column
    expect(layout.tableMinWidth).toBe('calc(min(160px, 100cqw - 10rem) + 10rem)')
    expect(layout.tableWidth).toBe('100%')
    expect(layout.envColumnWidth).toBeUndefined()
  })

  it("keeps a lone env on a phone's screen beside a key dragged wide", () => {
    // A width dragged on a wider screen in the same browser: the key gives way to the env's least width
    const layout = gridLayout({ ...base, checkedCount: 1, viewportWidth: 390, customKeyPx: 250 })
    expect(layout.keyColumnWidth).toBe('min(250px, 100cqw - 10rem)')
    expect(layout.tableMinWidth).toBe('calc(min(250px, 100cqw - 10rem) + 10rem)')
    // The scroll padding is set on the scroller itself, where a percentage measures it
    expect(layout.keyColumnInset).toBe('min(250px, 100% - 10rem)')
    // A slim column needs its room too
    expect(
      gridLayout({ ...base, checkedCount: 1, slimCount: 1, viewportWidth: 390, customKeyPx: 250 })
        .tableMinWidth
    ).toBe('calc(min(250px, 100cqw - 12.25rem) + 12.25rem)')
  })

  it('pages through several envs on a phone, each as wide as the room beside the key', () => {
    const layout = gridLayout({ ...base, checkedCount: 3, slimCount: 1, viewportWidth: 390 })
    const key = 'min(160px, 100cqw - 10rem)'
    expect(layout.envColumnWidth).toBe(`max(10rem, 100cqw - ${key})`)
    // The slim column still counts, though not in the room a page keeps beside the key
    expect(layout.tableWidth).toBe(`calc(${key} + 3 * max(10rem, 100cqw - ${key}) + 2.25rem)`)
    expect(layout.tableMinWidth).toBe(layout.tableWidth)
    // A user-set key width leaves the envs the rest
    expect(
      gridLayout({ ...base, checkedCount: 3, viewportWidth: 390, customKeyPx: 120 }).envColumnWidth
    ).toBe('max(10rem, 100cqw - min(120px, 100cqw - 10rem))')
    // From md up the envs share the table as before
    expect(
      gridLayout({ ...base, checkedCount: 3, viewportWidth: 800 }).envColumnWidth
    ).toBeUndefined()
  })

  it('keeps user-set env widths and lets the other envs share the rest', () => {
    const layout = gridLayout({ ...base, checkedCount: 3, longestKeyChars: 40, customWidthsPx: [600] })
    // 384px key + 600px + 2 × 24rem + 2.75rem trailing; the auto columns still stretch
    expect(layout.tableMinWidth).toBe('calc(984px + 50.75rem)')
    expect(layout.tableWidth).toBe('100%')
  })

  it('sizes the table to its columns when every checked env has a width', () => {
    const layout = gridLayout({
      ...base,
      checkedCount: 2,
      longestKeyChars: 40,
      customWidthsPx: [500, 520],
    })
    expect(layout.tableMinWidth).toBe('calc(1404px + 2.75rem)')
    expect(layout.tableWidth).toBe(layout.tableMinWidth)
  })

  it('lets user widths go below the defaults, down to 80px', () => {
    expect(
      gridLayout({ ...base, checkedCount: 2, longestKeyChars: 40, customWidthsPx: [100, 40] })
        .tableMinWidth
    ).toBe('calc(564px + 2.75rem)')
  })

  it('fills the grid with a single env until its column is dragged', () => {
    const filling = gridLayout({ ...base, checkedCount: 1 })
    expect(filling.tableWidth).toBe('100%')
    expect(filling.keyColumnInset).toBe('33.333%')

    // Dragged, the table stops at its columns. The key keeps the width it had: a third of the
    // grid, or of the table's 46rem minimum where the grid is narrower
    const dragged = gridLayout({ ...base, checkedCount: 1, customWidthsPx: [700] })
    expect(dragged.keyColumnWidth).toBe('max(33.333cqw, 15.333rem)')
    expect(dragged.tableWidth).toBe('calc(max(33.333cqw, 15.333rem) + 700px + 2.75rem)')
    expect(dragged.tableMinWidth).toBe(dragged.tableWidth)
    // The scroller can't measure itself in cqw: its scroll padding reads the same third as a percentage
    expect(dragged.keyColumnInset).toBe('max(33.333%, 15.333rem)')
  })

  it("counts the hidden envs' slim columns in a dragged single env's table", () => {
    const layout = gridLayout({ ...base, checkedCount: 1, slimCount: 2, customWidthsPx: [700] })
    // 2 × 2.25rem slim + 2.75rem trailing; the minimum's third grows with them (47rem / 3)
    expect(layout.tableWidth).toBe('calc(max(33.333cqw, 15.667rem) + 700px + 7.25rem)')
  })

  it('uses a user-set key width in place of the fitted one', () => {
    const layout = gridLayout({ ...base, checkedCount: 3, longestKeyChars: 40, customKeyPx: 150 })
    expect(layout.keyColumnWidth).toBe('150px')
    expect(layout.tableMinWidth).toBe('calc(150px + 74.75rem)')
    // ...and in place of the single-env ⅓
    const single = gridLayout({ ...base, checkedCount: 1, customKeyPx: 150 })
    expect(single.keyColumnWidth).toBe('150px')
    expect(single.tableMinWidth).toBe('calc(150px + 26.75rem)')
    // ...and beside a dragged single env, where both widths are the user's
    const both = gridLayout({ ...base, checkedCount: 1, customKeyPx: 150, customWidthsPx: [700] })
    expect(both.keyColumnWidth).toBe('150px')
    expect(both.tableWidth).toBe('calc(150px + 700px + 2.75rem)')
  })

  it('makes room for the new-environment column', () => {
    const layout = gridLayout({ ...base, checkedCount: 3, longestKeyChars: 40, trailingRem: 10.5 })
    expect(layout.tableMinWidth).toBe('calc(384px + 82.5rem)')
  })

  it('reserves room for slim (hidden) env columns', () => {
    const layout = gridLayout({ ...base, checkedCount: 2, slimCount: 2, longestKeyChars: 40 })
    // 2 × 24rem + 2 × 2.25rem slim + 2.75rem trailing
    expect(layout.tableMinWidth).toBe('calc(384px + 55.25rem)')
  })
})

describe('rowGutterRem', () => {
  it('fits the longest row number shown, at 0.45rem a digit', () => {
    expect(rowGutterRem(100)).toBeCloseTo(1.35)
    expect(rowGutterRem(9999)).toBeCloseTo(1.8)
    expect(rowGutterRem(12345)).toBeCloseTo(2.25)
  })

  it('is never narrower than two digits, which is what the checkbox needs', () => {
    expect(rowGutterRem(0)).toBeCloseTo(0.9)
    expect(rowGutterRem(7)).toBeCloseTo(0.9)
    expect(rowGutterRem(99)).toBeCloseTo(0.9)
  })

  it('carries into the key column width', () => {
    const keys = { ...base, checkedCount: 3, longestKeyChars: 40 }
    // 3.75rem chrome + 18.75rem key + 0.9rem = 374.4px → 376px; + 2.25rem = 396px → 400px
    expect(gridLayout({ ...keys, gutterRem: rowGutterRem(12) }).keyColumnWidth).toBe('376px')
    expect(gridLayout({ ...keys, gutterRem: rowGutterRem(12345) }).keyColumnWidth).toBe('400px')
  })
})

const live = (id: string, index: number): GridColumn => ({
  env: { id, name: id, index } as EnvironmentType,
  checked: true,
  pending: false,
})
const scheduled = (id: string, index: number, more: Partial<DeletedEnvironmentType> = {}) =>
  ({
    id,
    name: id,
    envType: 'CUSTOM',
    index,
    deletedAt: '2026-11-22T12:00:00Z',
    deletionScheduledFor: '2026-11-23T12:00:00Z',
    deletionDelayed: false,
    canRestore: true,
    ...more,
  }) as DeletedEnvironmentType
const ids = (columns: GridColumn[]) => columns.map((column) => column.env.id)

describe('withDeletedColumns', () => {
  it('leaves the columns as they are when nothing is scheduled for deletion', () => {
    const columns = [live('dev', 0), live('prod', 1)]
    expect(withDeletedColumns(columns, [])).toBe(columns)
  })

  it('puts an env back where it stood, as a slim column that carries its state', () => {
    const staging = scheduled('staging', 1)
    const columns = withDeletedColumns([live('dev', 0), live('prod', 2)], [staging])

    expect(ids(columns)).toEqual(['dev', 'staging', 'prod'])
    expect(columns[1]).toMatchObject({ checked: false, pending: false, deleted: staging })
    expect(columns[1].env.name).toBe('staging')
    // The live columns are untouched
    expect(columns[0].deleted).toBeUndefined()
    expect(columns[2].checked).toBe(true)
  })

  it('keeps one that stood first or last at that end', () => {
    const columns = [live('staging', 1), live('qa', 2)]
    expect(ids(withDeletedColumns(columns, [scheduled('dev', 0)]))).toEqual([
      'dev',
      'staging',
      'qa',
    ])
    expect(ids(withDeletedColumns(columns, [scheduled('prod', 3)]))).toEqual([
      'staging',
      'qa',
      'prod',
    ])
  })

  it('keeps several in the order they stood in, however they are listed', () => {
    const columns = withDeletedColumns(
      [live('dev', 0), live('prod', 3)],
      [scheduled('qa', 2), scheduled('staging', 1)]
    )
    expect(ids(columns)).toEqual(['dev', 'staging', 'qa', 'prod'])
  })

  it('stands after an env that has taken its place since', () => {
    // The live envs were reordered while it was scheduled, and one now has its index
    const columns = withDeletedColumns([live('prod', 0), live('dev', 1)], [scheduled('staging', 1)])
    expect(ids(columns)).toEqual(['prod', 'dev', 'staging'])
  })

  it('holds its place while the envs around it are reordered', () => {
    // dev, (staging), qa, prod. Prod is dragged to the front: the grid shows the new order at
    // once, with the indexes the server gave before
    const reordered = [live('prod', 3), live('dev', 0), live('qa', 2)]
    expect(ids(withDeletedColumns(reordered, [scheduled('staging', 1)]))).toEqual([
      'prod',
      'staging',
      'dev',
      'qa',
    ])
    // The server then numbers them as shown, the scheduled one keeping its place
    const confirmed = [live('prod', 0), live('dev', 2), live('qa', 3)]
    expect(ids(withDeletedColumns(confirmed, [scheduled('staging', 1)]))).toEqual([
      'prod',
      'staging',
      'dev',
      'qa',
    ])
  })

  it('draws an env that is in both lists once, as the env it is', () => {
    // Around a deletion or a restore the two lists, read separately, can both hold it
    const columns = [live('dev', 0), live('staging', 1)]
    expect(withDeletedColumns(columns, [scheduled('staging', 1)])).toBe(columns)

    const merged = withDeletedColumns(columns, [scheduled('staging', 1), scheduled('qa', 2)])
    expect(ids(merged)).toEqual(['dev', 'staging', 'qa'])
    expect(merged[1].deleted).toBeUndefined()
  })

  it('shows them alone when the app has no other env', () => {
    expect(ids(withDeletedColumns([], [scheduled('staging', 1), scheduled('dev', 0)]))).toEqual([
      'dev',
      'staging',
    ])
  })
})

describe('columnsSignature', () => {
  const signature = (more: Partial<DeletedEnvironmentType>) =>
    columnsSignature(withDeletedColumns([live('dev', 0)], [scheduled('staging', 1, more)]))

  it('changes when a scheduled env starts being deleted, or its deletion is held up', () => {
    const waiting = signature({})
    expect(signature({})).toBe(waiting)
    expect(signature({ canRestore: false })).not.toBe(waiting)
    expect(signature({ deletionDelayed: true })).not.toBe(waiting)
    expect(signature({ deletionScheduledFor: '2026-11-24T12:00:00Z' })).not.toBe(waiting)
  })
})

describe('canMoveColumn', () => {
  it('lets an env move only past another env, not past one scheduled for deletion', () => {
    const columns = withDeletedColumns(
      [live('dev', 1), live('prod', 2)],
      [scheduled('old', 0), scheduled('staging', 3)]
    )
    expect(ids(columns)).toEqual(['old', 'dev', 'prod', 'staging'])

    // Development is the first env that is left, with only the scheduled one before it
    expect(canMoveColumn(columns, 1, 'left')).toBe(false)
    expect(canMoveColumn(columns, 1, 'right')).toBe(true)
    expect(canMoveColumn(columns, 2, 'left')).toBe(true)
    expect(canMoveColumn(columns, 2, 'right')).toBe(false)
  })
})
