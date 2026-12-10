'use client'

import { ReactNode, useLayoutEffect, useRef } from 'react'

/** How long a row takes to open or to close (ms) */
export const ROW_EASE_MS = 400
// Past this many changed rows, the switch isn't eased
const MOST_ROWS = 60

/** What a row is to the eye: its key, or else a folder's or a group's name */
const nameOf = (row: HTMLTableRowElement) =>
  row.querySelector('input')?.value ?? row.cells[0]?.textContent ?? ''

// Opens or closes what a row's cells hold, padding included. A closing row's bottom line goes at
// `lineGoesAt` (0-1): kept to the end, it holds the row 1px open until the row is removed
const ease = (row: HTMLTableRowElement, height: number, lineGoesAt?: number) => {
  const out = lineGoesAt !== undefined
  const closed = { maxHeight: '0px', minHeight: '0px', paddingTop: '0px', paddingBottom: '0px' }
  const open = { maxHeight: `${height}px`, minHeight: '0px' }
  const timing = { duration: ROW_EASE_MS, easing: 'ease-in-out' }
  const noLine = { borderBottomWidth: '0px', borderBottomColor: 'transparent' }
  for (const cell of row.cells) {
    if (out)
      cell.animate([{ ...noLine, offset: lineGoesAt }, noLine], { ...timing, fill: 'forwards' })
    for (const content of cell.children)
      content.animate(
        [
          { ...closed, clipPath: 'inset(0)' },
          { ...open, clipPath: 'inset(0)' },
        ],
        { ...timing, direction: out ? 'reverse' : 'normal', fill: out ? 'forwards' : 'none' }
      )
  }
}

/**
 * Eases the rows a render added to or removed from the grid's body. A removed row is put back,
 * inert, where it stood, and removed once it has closed.
 */
export const easeRows = (body: HTMLTableSectionElement, records: MutationRecord[]) => {
  if (!body.animate || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
  // Only rows with the grid's current number of cells: not its empty state, nor rows from before
  // a column came or went
  const cells = body.closest('table')?.tHead?.rows[0]?.cells.length
  const fits = (node: Node): node is HTMLTableRowElement =>
    node instanceof HTMLTableRowElement && node.cells.length === cells
  if (![...body.rows].every(fits)) return

  const prevOf = new Map<Node, Node | null>()
  const added = new Set<Node>()
  for (const record of records) {
    record.removedNodes.forEach((node) => prevOf.set(node, record.previousSibling))
    record.addedNodes.forEach((node) => added.add(node))
  }
  // A row React only moved, or replaced with one of the same name (a rotation's keys), isn't eased
  const gone = [...prevOf.keys()].filter((node) => !node.isConnected).filter(fits)
  const fresh = [...added].filter((node) => node.isConnected && !prevOf.has(node)).filter(fits)
  const goneNames = new Set(gone.map(nameOf))
  const freshNames = new Set(fresh.map(nameOf))
  // Last first, so each finds the row it followed already back in place
  const leaving = gone.filter((row) => !freshNames.has(nameOf(row))).reverse()
  const arriving = fresh.filter((row) => !goneNames.has(nameOf(row)))

  // Rows still closing from an earlier switch
  const closing = body.querySelectorAll(':scope > [inert]')
  if (leaving.length + arriving.length <= MOST_ROWS) {
    for (const row of leaving) {
      let after = prevOf.get(row) ?? null
      while (after && after.parentNode !== body) after = prevOf.get(after) ?? null
      row.setAttribute('inert', '')
      body.insertBefore(row, after ? after.nextSibling : body.firstChild)
      setTimeout(() => row.remove(), ROW_EASE_MS)
    }
    const heights = [...leaving, ...arriving].map((row) => row.offsetHeight)
    // Staggered: many lines going at once show as a jolt
    leaving.forEach((row, at) => ease(row, heights[at], 0.3 + (0.4 * at) / leaving.length))
    arriving.forEach((row, at) => ease(row, heights[leaving.length + at]))
  }
  closing.forEach((row) => row.remove())
}

/** The grid's body: rows that come and go when the envs shown change are eased */
export const GridBody = ({
  envs,
  jumpTo,
  children,
}: {
  /** The envs shown: a change is a switch */
  envs: string
  /** The secret a link jumps to: nothing is eased under a jump */
  jumpTo: string | null
  children: ReactNode
}) => {
  const bodyRef = useRef<HTMLTableSectionElement>(null)
  const observerRef = useRef<MutationObserver | null>(null)
  const seenRef = useRef({ envs, jumpTo })

  useLayoutEffect(() => {
    // Its records are read on a switch and dropped otherwise
    const observer = new MutationObserver(() => {})
    observer.observe(bodyRef.current!, { childList: true })
    observerRef.current = observer
    return () => observer.disconnect()
  }, [])

  useLayoutEffect(() => {
    const records = observerRef.current?.takeRecords() ?? []
    const seen = seenRef.current
    seenRef.current = { envs, jumpTo }
    if (seen.envs === envs || seen.jumpTo !== jumpTo) return
    easeRows(bodyRef.current!, records)
    // Drop the records of its own changes
    observerRef.current?.takeRecords()
  })

  return <tbody ref={bodyRef}>{children}</tbody>
}
