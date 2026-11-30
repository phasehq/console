'use client'

import { useId, useMemo, useState } from 'react'
import { useQuery } from '@apollo/client'
import clsx from 'clsx'
import { FaArrowRight, FaPlus } from 'react-icons/fa'
import { Button } from '@/components/common/Button'
import { Input } from '@/components/common/Input'
import { agentPresetMeta } from '@/components/agents/AgentBrandIcons'
import GetAgentConnectionPresets from '@/graphql/queries/agents/getAgentConnectionPresets.gql'
import {
  groupPresets,
  readPresets,
  searchPresets,
  type ConnectionPreset,
} from '@/utils/agents/connectionPresets'

/**
 * The first step of a custom Connection: a well-known provider that
 * pre-fills the form, or, set apart below the providers, a blank form.
 * Presets are grouped by category.
 */
export function AgentPresetPicker({
  organisationId,
  onChoose,
}: {
  organisationId: string
  /** A preset, or null for a Custom HTTP Connection set up by hand. */
  onChoose: (preset: ConnectionPreset | null) => void
}) {
  const id = useId()
  const [query, setQuery] = useState('')
  const { data, loading, error } = useQuery(GetAgentConnectionPresets, {
    variables: { organisationId },
    skip: !organisationId,
  })
  const presets = useMemo(() => readPresets(data?.agentConnectionPresets), [data])
  const groups = useMemo(() => groupPresets(searchPresets(presets, query)), [presets, query])

  return (
    <div className="space-y-4">
      <p className="text-xs text-neutral-500">
        Pick a provider to fill in its hosts and where its secret goes. You still name the
        Connection and enter the secret.
      </p>
      {presets.length > 0 && (
        <Input
          id={`${id}-search`}
          aria-label="Search providers"
          placeholder="Search providers"
          value={query}
          setValue={setQuery}
          maxLength={64}
          autoComplete="off"
        />
      )}
      {loading && presets.length === 0 && (
        <p role="status" className="text-xs text-neutral-500">
          Loading providers
        </p>
      )}
      {error && presets.length === 0 && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          Providers could not be loaded. You can still set up the Connection by hand below.
        </p>
      )}
      {presets.length > 0 && groups.length === 0 && (
        <p className="text-xs text-neutral-500">No provider matches that search.</p>
      )}
      <div className="max-h-96 space-y-4 overflow-y-auto pr-1">
        {groups.map((group) => (
          <section key={group.category} aria-label={group.label} className="space-y-2">
            <h4 className="text-2xs font-semibold uppercase tracking-wider text-neutral-500">
              {group.label}
            </h4>
            <ul className="grid gap-2 sm:grid-cols-2">
              {group.presets.map((preset) => {
                const { Icon, iconClass } = agentPresetMeta(preset.id)
                return (
                  <li key={preset.id}>
                    <button
                      type="button"
                      onClick={() => onChoose(preset)}
                      className="flex h-full w-full items-start gap-3 rounded-lg border border-neutral-500/20 bg-neutral-500/5 px-3 py-2 text-left transition hover:border-emerald-500/50 hover:bg-neutral-500/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500"
                    >
                      <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border border-neutral-500/20 bg-white dark:bg-neutral-900">
                        <Icon aria-hidden="true" className={clsx('size-4', iconClass)} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm font-medium">{preset.name}</span>
                        <span className="mt-0.5 line-clamp-2 block text-2xs text-neutral-500">
                          {preset.description}
                        </span>
                      </span>
                      <FaArrowRight
                        aria-hidden="true"
                        className="mt-1 size-3 shrink-0 text-neutral-500"
                      />
                    </button>
                  </li>
                )
              })}
            </ul>
          </section>
        ))}
      </div>
      {/* Set apart from the providers, so it is not read as one of them. */}
      <div aria-hidden="true" className="flex items-center gap-3">
        <span className="h-px flex-1 bg-neutral-500/20" />
        <span className="text-2xs font-semibold uppercase tracking-wider text-neutral-500">or</span>
        <span className="h-px flex-1 bg-neutral-500/20" />
      </div>
      <section
        aria-label="Set up by hand"
        className="flex flex-col gap-3 rounded-lg border border-dashed border-neutral-500/30 px-3 py-3 sm:flex-row sm:items-center sm:justify-between"
      >
        <span className="min-w-0">
          <span className="block text-sm font-medium">Not listed here?</span>
          <span className="block text-2xs text-neutral-500">
            Set up the Connection by hand: enter its hosts and where its secret goes.
          </span>
        </span>
        {/* Its own row on phones, and never squeezed: the label is never cut off. */}
        <span className="shrink-0">
          <Button type="button" variant="secondary" icon={FaPlus} onClick={() => onChoose(null)}>
            Custom HTTP Connection
          </Button>
        </span>
      </section>
    </div>
  )
}
