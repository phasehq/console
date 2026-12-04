import { DeletedEnvironmentType, EnvironmentType } from '@/apollo/graphql'

/** One environment column in the secrets grid */
export type GridColumn = {
  env: EnvironmentType
  /** Checked envs are full editable columns; one still decrypting is slim until it can be edited */
  checked: boolean
  /** Still decrypting in the background */
  pending: boolean
  /** An env that is scheduled for deletion: a slim column where it stood, with nothing in it */
  deleted?: DeletedEnvironmentType
}

// Cell contents can only fill their row (h-full) in every browser when the table, rows and
// cells all have a height: Firefox resolves h-full against a bare `td { height: 1px }`.
// Rows still size to their content.
export const GRID_TABLE = 'h-px w-full table-fixed border-separate border-spacing-0 [&_tr]:h-full'
export const GRID_CELL_BASE = 'h-full p-0 border-b border-r border-neutral-500/20'
/** Row background; sticky cells need it too since content scrolls underneath them */
export const GRID_ROW_BG = 'bg-zinc-100 dark:bg-zinc-800'
/** A row's key cell lights up while any cell in the row is hovered (rows are `group`s) */
export const GRID_KEY_ROW_HOVER = 'group-hover:bg-zinc-200 dark:group-hover:bg-zinc-700'
/** Sticky first column (pair with a background) */
export const GRID_KEY_CELL = 'sticky left-0 z-30 border-l'
/** The last column, after the envs: the new-environment column (`NEW_ENV_CELL`). None on a phone:
 * the menus offer a new environment, and a tap on the edge would open it */
export const GRID_TRAILING_CELL = 'border-l !border-r-0 max-md:hidden'
/** Marks the cells of the new-environment column: the grid opens the dialog from any of them */
export const NEW_ENV_CELL = { 'data-new-env-cell': '' }
/** The lane of an env that is scheduled for deletion: struck out, as nothing in it can be read or edited */
export const GRID_DELETED_LANE =
  'bg-[repeating-linear-gradient(135deg,transparent_0_5px,rgb(113_113_122/0.22)_5px_6px)] dark:bg-[repeating-linear-gradient(135deg,transparent_0_5px,rgb(255_255_255/0.09)_5px_6px)]'

/** Line down the left of a rotating/dynamic group, from its header through its rows */
export const GROUP_ACCENT =
  'shadow-[inset_2px_0_0_theme(colors.zinc.400)] dark:shadow-[inset_2px_0_0_theme(colors.zinc.500)]'

// Widths in rem
const KEY_MIN_SINGLE = 10
// Env columns' least widths, wider from xl up: room to read a value beside its buttons
const ENV_MIN = 17
const ENV_MIN_XL = 24
// A phone's lone value column: what it keeps when the key is long, its buttons inside the cell
const ENV_MIN_PHONE = 10
/** Below Tailwind's md: a phone, where one env shows at a time and the table fits the screen */
export const PHONE_MAX = 768
// About as wide as a row is tall
export const SLIM_COLUMN_WIDTH = '2.25rem'
const SLIM_REM = 2.25
/** Trailing column without the new-environment action */
export const TRAILING_REM = 2.75
/** The new-environment column: "+ New environment", plus a plan label when it's paywalled */
export const NEW_ENV_COLUMN_REM = 10.5
export const NEW_ENV_COLUMN_UPSELL_REM = 13.5
/** The trailing column's "+N more" tab, for the envs not shown beside the columns */
export const MORE_TABS_COLUMN_REM = 6.25
/** The new-environment action beside it, a + alone */
export const NEW_ENV_BUTTON_REM = 2.5
/** Bounds for columns the user drags (key or env); below the defaults is allowed */
export const COLUMN_MIN_PX = 80
// Past any width an env has when it fills the grid alone, so a drag starts from where the column is
export const COLUMN_MAX_PX = 4096

// Keys render in JetBrains Mono (0.6em advance) with tracking-wide (0.025em), so their
// width follows from the character count
const MONO_CHAR_EM = 0.625
// Folder names are Inter; 0.6em per character covers typical lowercase names
const SANS_CHAR_EM = 0.6
// Gaps, cell and input padding, and room for the tag/comment indicators; the row-number gutter comes on top
const KEY_CELL_CHROME_REM = 3.75
// Chevron, folder icon, gaps and padding
const FOLDER_CELL_CHROME_REM = 3.25
// The key column's floor past the row-number gutter and the row's folder indent: room for a key
// beside its tag and comment buttons, which show from 12rem (AppSecretRow). Wider at 2xl, where
// keys are set larger
const KEY_MENU_REM = 12
const KEY_MENU_REM_2XL = 13
const KEY_MENU_INSET_REM = 1.625
// Row numbers are JetBrains Mono at text-2xs: 0.6em of 0.75rem a digit
const ROW_NUMBER_DIGIT_REM = 0.45
// The Tags button shows a dot per tag, up to four, then "+N"
const TAG_DOTS_REM = 0.25
const TAG_DOT_REM = 0.5625
const TAG_MORE_REM = 0.75
const KEY_MAX_REM = 30
const BREAKPOINT_XL = 1280
const BREAKPOINT_2XL = 1536

/** Width of the row-number gutter: the longest number shown, and never narrower than its checkbox (two digits) */
export const rowGutterRem = (maxRowNumber: number) =>
  Math.max(String(Math.max(Math.floor(maxRowNumber), 0)).length, 2) * ROW_NUMBER_DIGIT_REM
/** The gutter's width in a row; the grid's table sets --row-gutter from `rowGutterRem` */
export const ROW_GUTTER_WIDTH = 'w-[var(--row-gutter,0.9rem)]'

export type GridLayoutInput = {
  checkedCount: number
  slimCount: number
  viewportWidth: number
  rootFontPx: number
  /** Longest key (or dynamic key name) among the shown rows */
  longestKeyChars: number
  /** Longest folder name among the shown folders */
  longestFolderChars: number
  /** Deepest folder level among the shown secret rows */
  maxRowDepth: number
  /** Most tags on any shown key */
  maxTagCount: number
  /** Width of the row-number gutter (`rowGutterRem`) */
  gutterRem: number
  /** User-set widths of the checked envs that have one (the rest share the space left) */
  customWidthsPx: number[]
  /** User-set key column width, replacing the fitted one */
  customKeyPx?: number
  trailingRem: number
}

export type GridLayout = {
  keyColumnWidth: string
  /** The key column's width as the scroller's scroll padding reads it */
  keyColumnInset: string
  tableMinWidth: string
  tableWidth: string
  /** An auto-width env column's least width */
  envMinPx: number
  /** A phone's width for every checked env when several are shown: the room beside the key */
  envColumnWidth?: string
}

/** The key column's floor for the rows on screen: their deepest indent and most tag dots */
export const keyMenuFloorRem = (
  is2xl: boolean,
  maxTagCount: number,
  maxRowDepth: number,
  gutterRem: number
) => {
  const tagDots =
    maxTagCount > 0
      ? TAG_DOTS_REM + Math.min(maxTagCount, 4) * TAG_DOT_REM + (maxTagCount > 4 ? TAG_MORE_REM : 0)
      : 0
  return (
    KEY_MENU_INSET_REM +
    gutterRem +
    (is2xl ? KEY_MENU_REM_2XL : KEY_MENU_REM) +
    tagDots +
    maxRowDepth
  )
}

/**
 * Column widths for the grid. One checked env lays out like the single-env
 * editor (key ⅓, value ⅔). With more, the key column fits its longest key or
 * folder name; envs the user resized keep their width and the others share
 * the rest, at least ENV_MIN each, scrolling sideways once the viewport can't
 * fit that. When every checked env has a width (the lone one included), the
 * table is exactly as wide as its columns instead of stretching them. A
 * user-set key width replaces the fitted (or ⅓) one in every layout. User
 * widths may go below the defaults. A phone shows one env at a time beside
 * the fitted key, with no trailing column: each env takes the rest of the
 * screen, and several page sideways. There the key never leaves an env less
 * than its least width.
 */
export const gridLayout = ({
  checkedCount,
  slimCount,
  viewportWidth,
  rootFontPx,
  longestKeyChars,
  longestFolderChars,
  maxRowDepth,
  maxTagCount,
  gutterRem,
  customWidthsPx,
  customKeyPx,
  trailingRem,
}: GridLayoutInput): GridLayout => {
  const envMinRem = viewportWidth >= BREAKPOINT_XL ? ENV_MIN_XL : ENV_MIN
  const envMinPx = envMinRem * rootFontPx
  const envsRem = Math.max(checkedCount, 1) * envMinRem
  const fixedRem = slimCount * SLIM_REM + trailingRem
  const is2xl = viewportWidth >= BREAKPOINT_2XL
  const floorRem = keyMenuFloorRem(is2xl, maxTagCount, maxRowDepth, gutterRem)

  // Table columns treat calc()/min() mixing % and lengths as auto, so each width is one unit
  if (checkedCount <= 1 && viewportWidth >= PHONE_MAX) {
    // The key's third of the table keeps the key column's floor
    const minRem = Math.ceil(
      Math.max((envsRem + fixedRem) / (2 / 3), KEY_MIN_SINGLE * 3, floorRem * 3)
    )
    const keyPx = customKeyPx !== undefined ? clampColumnPx(customKeyPx) : undefined
    const alonePx = checkedCount === 1 ? customWidthsPx[0] : undefined
    if (alonePx !== undefined) {
      // The table stops at its columns, so the key's third can no longer be a share of the table:
      // it is a third of the grid (the table's width until now). Inside the grid cqw measures
      // that; on the scroller itself a percentage does
      const third = (unit: string) => `max(33.333${unit}, ${+(minRem / 3).toFixed(3)}rem)`
      const key = keyPx !== undefined ? `${keyPx}px` : third('cqw')
      const width = `calc(${key} + ${clampColumnPx(alonePx)}px + ${fixedRem}rem)`
      return {
        keyColumnWidth: key,
        keyColumnInset: keyPx !== undefined ? `${keyPx}px` : third('%'),
        tableMinWidth: width,
        tableWidth: width,
        envMinPx,
      }
    }
    if (keyPx !== undefined) {
      return {
        keyColumnWidth: `${keyPx}px`,
        keyColumnInset: `${keyPx}px`,
        tableMinWidth: `calc(${keyPx}px + ${envsRem + fixedRem}rem)`,
        tableWidth: '100%',
        envMinPx,
      }
    }
    return {
      keyColumnWidth: '33.333%',
      keyColumnInset: '33.333%',
      tableMinWidth: `${minRem}rem`,
      tableWidth: '100%',
      envMinPx,
    }
  }

  const fontRem = is2xl ? 0.8125 : 0.75
  const contentRem = Math.max(
    KEY_CELL_CHROME_REM + gutterRem + longestKeyChars * fontRem * MONO_CHAR_EM,
    FOLDER_CELL_CHROME_REM + longestFolderChars * fontRem * SANS_CHAR_EM
  )
  const floorPx = floorRem * rootFontPx
  // Long keys stop at 40% of the viewport (or 30rem) so values keep room. The floor wins over
  // that cap except on phones
  const capPx = Math.min(KEY_MAX_REM * rootFontPx, 0.4 * viewportWidth)
  const fittedPx = Math.min(Math.max(contentRem * rootFontPx, floorPx), capPx)
  // 8px steps: typing a longer key re-lays out the table every few characters, not every one
  const stepped = (px: number) =>
    customKeyPx !== undefined ? clampColumnPx(customKeyPx) : Math.ceil(px / 8) * 8

  if (viewportWidth < PHONE_MAX) {
    const slimRem = slimCount * SLIM_REM
    // The key gives way to an env's least width on screen. Widths are kept per browser, so one
    // dragged on a wider screen comes along, and would push the env out of view. The scroller is a
    // size container: 100cqw is its width; on the scroller itself (its scroll padding) a
    // percentage measures it
    const roomRem = ENV_MIN_PHONE + (checkedCount <= 1 ? slimRem : 0)
    const keyPx = stepped(fittedPx)
    const key = `min(${keyPx}px, 100cqw - ${roomRem}rem)`
    const keyInset = `min(${keyPx}px, 100% - ${roomRem}rem)`
    if (checkedCount <= 1) {
      return {
        keyColumnWidth: key,
        keyColumnInset: keyInset,
        tableMinWidth: `calc(${key} + ${roomRem}rem)`,
        tableWidth: '100%',
        envMinPx: ENV_MIN_PHONE * rootFontPx,
      }
    }
    // Every env as wide as a lone one, so the grid pages from one to the next
    const page = `max(${ENV_MIN_PHONE}rem, 100cqw - ${key})`
    const tableWidth = `calc(${key} + ${checkedCount} * ${page} + ${slimRem}rem)`
    return {
      keyColumnWidth: key,
      keyColumnInset: keyInset,
      tableMinWidth: tableWidth,
      tableWidth,
      envMinPx: ENV_MIN_PHONE * rootFontPx,
      envColumnWidth: page,
    }
  }

  const width = stepped(Math.max(fittedPx, floorPx))

  const customPx = customWidthsPx.reduce((sum, px) => sum + clampColumnPx(px), 0)
  const autoCount = Math.max(checkedCount - customWidthsPx.length, 0)
  const tableMinWidth = `calc(${width + customPx}px + ${autoCount * envMinRem + fixedRem}rem)`

  return {
    keyColumnWidth: `${width}px`,
    keyColumnInset: `${width}px`,
    tableMinWidth,
    tableWidth: autoCount > 0 ? '100%' : tableMinWidth,
    envMinPx,
  }
}

/** A user-set column width, within COLUMN_MIN_PX..COLUMN_MAX_PX */
export const clampColumnPx = (px: number) =>
  Math.round(Math.min(Math.max(px, COLUMN_MIN_PX), COLUMN_MAX_PX))

/** Content signature, so rows can reference-compare a memoized column list */
export const columnsSignature = (columns: GridColumn[]) =>
  columns
    .map((c) =>
      [
        c.env.id,
        c.env.name,
        c.env.color,
        c.checked ? 1 : 0,
        c.pending ? 1 : 0,
        c.deleted
          ? `${c.deleted.deletionScheduledFor}${c.deleted.canRestore ? 1 : 0}${c.deleted.deletionDelayed ? 1 : 0}`
          : '',
      ].join(':')
    )
    .join(',')

/** Whether an env has another to trade places with on that side: one scheduled for deletion is no place to move to */
export const canMoveColumn = (columns: GridColumn[], index: number, direction: 'left' | 'right') =>
  (direction === 'left' ? columns.slice(0, index) : columns.slice(index + 1)).some(
    (column) => !column.deleted
  )

/**
 * The env columns, with the envs that are scheduled for deletion slotted in where they stood.
 * A place is counted in envs, not read off the columns' order: each stands after as many envs
 * as come before it in the app's order (one with the same index among them), so it holds its
 * place while the envs around it are being reordered. The server keeps it the same way.
 */
export const withDeletedColumns = (
  columns: GridColumn[],
  deleted: DeletedEnvironmentType[]
): GridColumn[] => {
  // The two lists are read separately: around a deletion or a restore an env can be in both,
  // and it is drawn once, as the env it still is or is again
  const liveIds = new Set(columns.map((column) => column.env.id))
  const scheduled = deleted.filter((environment) => !liveIds.has(environment.id))
  if (scheduled.length === 0) return columns
  const indexes = columns.map((column) => column.env.index ?? 0)
  const merged = [...columns]
  scheduled
    .sort((a, b) => a.index - b.index)
    .forEach((environment, nth) => {
      const before = indexes.filter((index) => index <= environment.index).length
      merged.splice(before + nth, 0, {
        env: {
          id: environment.id,
          name: environment.name,
          index: environment.index,
        } as EnvironmentType,
        checked: false,
        pending: false,
        deleted: environment,
      })
    })
  return merged
}
