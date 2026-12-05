'use client'

import { useState } from 'react'

/**
 * The hosts a Connection reaches, one per line. A long list shows its first few and a
 * button that shows the rest, so it never pushes the rest of the details out of view.
 */
export function AgentHostList({ hosts, limit = 3 }: { hosts: string[]; limit?: number }) {
  const [showAll, setShowAll] = useState(false)
  const shown = showAll ? hosts : hosts.slice(0, limit)
  return (
    <div className="space-y-0.5">
      <ul aria-label="Hosts" className="space-y-0.5">
        {shown.map((host) => (
          <li key={host}>
            <code className="block break-all text-xs">{host}</code>
          </li>
        ))}
      </ul>
      {hosts.length > limit && (
        <button
          type="button"
          onClick={() => setShowAll((current) => !current)}
          className="text-2xs font-medium text-emerald-700 hover:underline dark:text-emerald-400"
        >
          {showAll ? 'Show fewer' : `Show all ${hosts.length}`}
        </button>
      )}
    </div>
  )
}
