'use client'

import { ReactNode, useLayoutEffect, useRef } from 'react'

/** How long a row takes to open or to close (ms) */
export const ROW_EASE_MS = 450
// Past this many rows at once the grid is another list altogether, and swaps as a page would
const MOST_ROWS = 60

/** What a row is to the eye: its key, or else a folder's or a group's name */
const nameOf = (row: HTMLTableRowElement) =>
  row.querySelector('input')?.value ?? row.cells[0]?.textContent ?? ''

// A row is as tall as what its cells hold, so that is what opens and closes: down to nothing,
// its padding included, and clipped to what is open of it. Nothing fades: a row is covered
// and uncovered at full strength, as if by the row under it. One that closes gives
// `lineGoesAt`, how far through its own line under it goes
const ease = (row: HTMLTableRowElement, height: number, lineGoesAt?: number) => {
  const out = lineGoesAt !== undefined
  const closed = { maxHeight: '0px', minHeight: '0px', paddingTop: '0px', paddingBottom: '0px' }
  const open = { maxHeight: `${height}px`, minHeight: '0px' }
  // The same curve run both ways: a row closes by as much as another opens, and what is under
  // them stays where it is
  const timing = { duration: ROW_EASE_MS, easing: 'ease-in-out' }
  // Kept to the end, the line would close against the one above, and hold the row a pixel open
  // until it is removed: the rows under it would then step up at a standstill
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
 * Eases the rows a render added to the grid's body or took from it, given the body's child
 * changes in that render. A new row slides open. One taken away is put back where it stood,
 * out of reach, to slide shut before it goes.
 */
export const easeRows = (body: HTMLTableSectionElement, records: MutationRecord[]) => {
  if (!body.animate || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return
  // Only rows that fit the grid as it is now: its empty state spans it, and a row from before a
  // column came or went has another number of cells. An emptied grid has nothing to ease into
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
  // Taken out and put back, a row has only moved...
  const gone = [...prevOf.keys()].filter((node) => !node.isConnected).filter(fits)
  const fresh = [...added].filter((node) => node.isConnected && !prevOf.has(node)).filter(fits)
  // ...and one that a row of its name replaces is still that row to the eye: a rotation's keys,
  // which another env's rotation holds
  const goneNames = new Set(gone.map(nameOf))
  const freshNames = new Set(fresh.map(nameOf))
  // Last first: each then finds the row it stood after back in its place
  const leaving = gone.filter((row) => !freshNames.has(nameOf(row))).reverse()
  const arriving = fresh.filter((row) => !goneNames.has(nameOf(row)))

  // Rows still closing from the switch before this one are done with
  const closing = body.querySelectorAll(':scope > [inert]')
  if (leaving.length + arriving.length <= MOST_ROWS) {
    // Straight after the row each followed, ahead of any new one: nothing has moved yet
    for (const row of leaving) {
      let after = prevOf.get(row) ?? null
      while (after && after.parentNode !== body) after = prevOf.get(after) ?? null
      row.setAttribute('inert', '')
      body.insertBefore(row, after ? after.nextSibling : body.firstChild)
      setTimeout(() => row.remove(), ROW_EASE_MS)
    }
    // Measured together, before any of them starts to move
    const heights = [...leaving, ...arriving].map((row) => row.offsetHeight)
    // Their lines go one after another through the middle, where the rows move fastest: a
    // line is a whole pixel, and many going at once would show as a jolt
    leaving.forEach((row, at) => ease(row, heights[at], 0.3 + (0.4 * at) / leaving.length))
    arriving.forEach((row, at) => ease(row, heights[leaving.length + at]))
  }
  closing.forEach((row) => row.remove())
}

/**
 * The grid's body. Switching envs changes the keys listed, not only their values: the rows that
 * come and go with a switch are eased, so that the change of keys is seen.
 */
export const GridBody = ({
  envs,
  jumpTo,
  children,
}: {
  /** The envs asked for: a change is a switch */
  envs: string
  /** The secret a link jumps to. Its row is scrolled to, so nothing moves under a jump */
  jumpTo: string | null
  children: ReactNode
}) => {
  const bodyRef = useRef<HTMLTableSectionElement>(null)
  const observerRef = useRef<MutationObserver | null>(null)
  const seenRef = useRef({ envs, jumpTo })

  useLayoutEffect(() => {
    // Read on a switch alone: at any other time its records are dropped as they come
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
    // Its own changes to the body are not a later render's
    observerRef.current?.takeRecords()
  })

  return <tbody ref={bodyRef}>{children}</tbody>
}
