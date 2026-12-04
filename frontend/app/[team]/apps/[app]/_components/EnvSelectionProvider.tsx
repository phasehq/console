'use client'

import {
  ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useSearchParams } from 'next/navigation'
import { EnvironmentType } from '@/apollo/graphql'
import { ENV_SELECTION_PARAM } from '@/utils/appLinks'

const storageKey = (appId: string) => `phase-env-selection-${appId}`
const phoneStartKey = (appId: string) => `phase-env-phone-start-${appId}`

const readStorage = (appId: string): string[] | null => {
  if (typeof window === 'undefined') return null
  try {
    const parsed = JSON.parse(localStorage.getItem(storageKey(appId)) ?? 'null')
    return Array.isArray(parsed) && parsed.length > 0 ? parsed : null
  } catch {
    return null
  }
}

const writeStorage = (appId: string, ids: string[] | null) => {
  try {
    if (ids === null) localStorage.removeItem(storageKey(appId))
    else localStorage.setItem(storageKey(appId), JSON.stringify(ids))
  } catch {
    // Storage can be unavailable (private mode, blocked site data) — the URL still carries it
  }
}

const parseParam = (value: string | null | undefined): string[] | null => {
  const ids = (value ?? '').split(',').filter(Boolean)
  return ids.length > 0 ? ids : null
}

/** Commas are valid in a query string, so keep `envs=a,b` readable */
const toQueryString = (params: URLSearchParams) => params.toString().replace(/%2C/g, ',')

// A full selection is stored as "all" so newly created envs show up automatically
const normalizeSelection = (ids: string[], allEnvIds: string[]) =>
  allEnvIds.every((id) => ids.includes(id)) ? null : ids

type Solo = { envId: string; previous: string[] | null }

/**
 * What showing an isolated env's neighbours again brings back: the envs shown before it was
 * isolated, and it with them. All envs when that isn't known, or none of those are left.
 */
const restoredSelection = (solo: Solo | null, envId: string, allEnvIds: string[]) => {
  const previous =
    solo?.envId === envId && solo.previous
      ? allEnvIds.filter((id) => id !== envId && solo.previous!.includes(id))
      : []
  return previous.length > 0 ? normalizeSelection([...previous, envId], allEnvIds) : null
}

/**
 * Applies the env selection to a list of environments. `null` means all envs.
 * Stale ids (e.g. deleted envs) are ignored; if nothing valid remains, all
 * envs are shown.
 */
export const filterEnvSelection = <T extends Partial<EnvironmentType>>(
  envs: T[],
  selection: string[] | null
): T[] => {
  if (!selection) return envs
  const filtered = envs.filter((env) => selection.includes(env.id!))
  return filtered.length > 0 ? filtered : envs
}

/**
 * The envs the grid shows in full and edits: those of the selection it has decrypted. One still
 * decrypting is left out, since what it holds isn't known yet. When that leaves none, none it is:
 * the envs that have loaded were not asked for, and must not become the ones that are edited.
 */
export const loadedEnvSelection = <T extends Partial<EnvironmentType>>(
  envs: T[],
  selection: string[] | null,
  pendingEnvIds: readonly string[]
): T[] => {
  const selected = filterEnvSelection(envs, selection)
  return pendingEnvIds.length > 0
    ? selected.filter((env) => !pendingEnvIds.includes(env.id!))
    : selected
}

type EnvSelectionContextType = {
  /** Checked env ids; null = all envs */
  selectedEnvIds: string[] | null
  /** Checks or unchecks one env. At least one env stays checked. */
  toggleEnv: (envId: string, allEnvIds: string[]) => void
  /** Shows only this env; when it's already the only one shown, restores the previous selection */
  soloEnv: (envId: string, allEnvIds: string[]) => void
  /** How many other envs `soloEnv` brings back once this env is the only one shown */
  restoreCount: (envId: string, allEnvIds: string[]) => number
  showAllEnvs: () => void
  /**
   * Narrows the selection to its first env, the first time a phone opens the app: once per app,
   * and never over a link's envs. The others come back from the Environments menu
   */
  startOnOneEnv: (allEnvIds: string[]) => void
  /** Carries an env selection from the URL onto an in-app link */
  withEnvSelection: (href: string) => string
}

const EnvSelectionContext = createContext<EnvSelectionContextType>({
  selectedEnvIds: null,
  toggleEnv: () => {},
  soloEnv: () => {},
  restoreCount: () => 0,
  showAllEnvs: () => {},
  startOnOneEnv: () => {},
  withEnvSelection: (href) => href,
})

export const useEnvSelection = () => useContext(EnvSelectionContext)

/**
 * Holds which environments the secrets grid shows as full columns. The URL's
 * `?envs=` wins so views can be shared and bookmarked; without it the app's
 * last selection (localStorage) applies.
 */
export const EnvSelectionProvider = ({
  appId,
  children,
}: {
  appId: string
  children: ReactNode
}) => {
  const searchParams = useSearchParams()
  const urlParam = searchParams?.get(ENV_SELECTION_PARAM)
  const urlSelection = useMemo(() => parseParam(urlParam), [urlParam])

  const [stored, setStored] = useState<string[] | null>(() => readStorage(appId))

  // The layout — and this provider — are reused when navigating between apps
  const loadedAppRef = useRef(appId)
  useEffect(() => {
    if (loadedAppRef.current !== appId) {
      loadedAppRef.current = appId
      setStored(readStorage(appId))
    }
  }, [appId])

  const selectedEnvIds = urlSelection ?? stored

  // State, not a ref: the isolated env's header shows how many envs a click brings back
  const [solo, setSolo] = useState<Solo | null>(null)

  const apply = useCallback(
    (ids: string[] | null) => {
      writeStorage(appId, ids)
      setStored(ids)
      // The native history API syncs with Next's router without a server round trip
      const params = new URLSearchParams(window.location.search)
      if (ids) params.set(ENV_SELECTION_PARAM, ids.join(','))
      else params.delete(ENV_SELECTION_PARAM)
      const qs = toQueryString(params)
      window.history.replaceState(
        null,
        '',
        qs ? `${window.location.pathname}?${qs}` : window.location.pathname
      )
    },
    [appId]
  )

  const shownOf = useCallback(
    (allEnvIds: string[]) => {
      const shown = selectedEnvIds
        ? allEnvIds.filter((id) => selectedEnvIds.includes(id))
        : allEnvIds
      return shown.length > 0 ? shown : allEnvIds
    },
    [selectedEnvIds]
  )

  const toggleEnv = useCallback(
    (envId: string, allEnvIds: string[]) => {
      const shown = shownOf(allEnvIds)
      if (shown.includes(envId)) {
        if (shown.length === 1) return
        setSolo(null)
        apply(normalizeSelection(shown.filter((id) => id !== envId), allEnvIds))
      } else {
        apply(normalizeSelection([...shown, envId], allEnvIds))
      }
    },
    [shownOf, apply]
  )

  const soloEnv = useCallback(
    (envId: string, allEnvIds: string[]) => {
      const shown = shownOf(allEnvIds)
      if (shown.length === 1 && shown[0] === envId) {
        setSolo(null)
        apply(restoredSelection(solo, envId, allEnvIds))
        return
      }
      // From one env alone to another, as tabs switch: the way back is still to what was shown
      // before the first of them, if that's known
      const previous =
        shown.length === 1 ? (solo?.envId === shown[0] ? solo.previous : null) : selectedEnvIds
      setSolo({ envId, previous })
      apply(normalizeSelection([envId], allEnvIds))
    },
    [shownOf, apply, selectedEnvIds, solo]
  )

  const restoreCount = useCallback(
    (envId: string, allEnvIds: string[]) => {
      const restored = restoredSelection(solo, envId, allEnvIds)
      return (restored ?? allEnvIds).filter((id) => id !== envId).length
    },
    [solo]
  )

  const showAllEnvs = useCallback(() => {
    setSolo(null)
    apply(null)
  }, [apply])

  // Also kept in memory: where storage can't remember it, a choice made since must still stand
  const startedRef = useRef(new Set<string>())
  const startOnOneEnv = useCallback(
    (allEnvIds: string[]) => {
      if (startedRef.current.has(appId)) return
      startedRef.current.add(appId)
      if (urlSelection) return
      try {
        if (localStorage.getItem(phoneStartKey(appId))) return
        localStorage.setItem(phoneStartKey(appId), '1')
      } catch {
        // Storage can be unavailable: then once per visit
      }
      const shown = shownOf(allEnvIds)
      // As a tap on its name in the Environments menu would: tapping it again shows the rest
      if (shown.length > 1) soloEnv(shown[0], allEnvIds)
    },
    [appId, urlSelection, shownOf, soloEnv]
  )

  const withEnvSelection = useCallback(
    (href: string) => {
      if (!urlSelection) return href
      const [path, query = ''] = href.split('?')
      const params = new URLSearchParams(query)
      params.set(ENV_SELECTION_PARAM, urlSelection.join(','))
      return `${path}?${toQueryString(params)}`
    },
    [urlSelection]
  )

  const value = useMemo(
    () => ({
      selectedEnvIds,
      toggleEnv,
      soloEnv,
      restoreCount,
      showAllEnvs,
      startOnOneEnv,
      withEnvSelection,
    }),
    [
      selectedEnvIds,
      toggleEnv,
      soloEnv,
      restoreCount,
      showAllEnvs,
      startOnOneEnv,
      withEnvSelection,
    ]
  )

  return <EnvSelectionContext.Provider value={value}>{children}</EnvSelectionContext.Provider>
}
