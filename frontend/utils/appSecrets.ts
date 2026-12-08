import { ApiSecretTypeChoices, EnvironmentType, SecretTagType, SecretType } from '@/apollo/graphql'
import { AppSecret } from '@/app/[team]/apps/[app]/types'
import {
  KeyAt,
  KeyState,
  ReferenceContext,
  ReferenceValidationError,
  validateSecretReferences,
} from '@/utils/secretReferences'
import { areTagsAreSame } from '@/utils/tags'

// Client-side flag carried on staged deletions (not part of the GraphQL type)
type SecretWithFlags = SecretType & { stagedForDelete?: boolean }

type EnvEntry = AppSecret['envs'][number]

const entryFor = (row: AppSecret | undefined, envId: string): EnvEntry | undefined =>
  row?.envs.find((entry) => entry.env.id === envId)

/** Field-level equality of two env secrets, including the client-only delete flag */
export const envSecretsEqual = (
  a: SecretWithFlags | null | undefined,
  b: SecretWithFlags | null | undefined
): boolean => {
  if (!a || !b) return !a && !b
  return (
    a.id === b.id &&
    a.key === b.key &&
    (a.path || '/') === (b.path || '/') &&
    a.value === b.value &&
    a.type === b.type &&
    (a.comment ?? '') === (b.comment ?? '') &&
    areTagsAreSame(a.tags ?? [], b.tags ?? []) &&
    (a.stagedForDelete ?? false) === (b.stagedForDelete ?? false)
  )
}

/** True if the client row differs from its server copy in any env (or is new) */
export const appSecretRowIsEdited = (server: AppSecret | undefined, client: AppSecret): boolean => {
  if (!server) return true
  if (server.key !== client.key) return true
  return client.envs.some(
    (entry) => !envSecretsEqual(entryFor(server, entry.env.id!)?.secret, entry.secret)
  )
}

/** Ids of the envs that have undeployed changes */
export const dirtyEnvIds = (server: AppSecret[], client: AppSecret[]): Set<string> => {
  const dirty = new Set<string>()
  const serverById = new Map(server.map((row) => [row.id, row]))
  const clientIds = new Set<string>()

  for (const row of client) {
    clientIds.add(row.id)
    const serverRow = serverById.get(row.id)
    for (const entry of row.envs) {
      const envId = entry.env.id
      if (envId && !envSecretsEqual(entryFor(serverRow, envId)?.secret, entry.secret))
        dirty.add(envId)
    }
  }

  // Server rows dropped from the client copy count against every env they live in
  for (const row of server) {
    if (clientIds.has(row.id)) continue
    for (const entry of row.envs) if (entry.secret && entry.env.id) dirty.add(entry.env.id)
  }

  return dirty
}

/**
 * Rebases unsaved client edits onto a fresh server snapshot: entries the user
 * hasn't touched take the new server copy, edited entries are kept. Rows that
 * only exist in the new snapshot are appended.
 */
export const mergeAppSecretsUpdate = (
  prevServer: AppSecret[],
  prevClient: AppSecret[],
  nextServer: AppSecret[],
  environments: Partial<EnvironmentType>[]
): AppSecret[] => {
  const prevServerById = new Map(prevServer.map((row) => [row.id, row]))
  const nextServerById = new Map(nextServer.map((row) => [row.id, row]))
  const merged: AppSecret[] = []
  const seen = new Set<string>()

  for (const clientRow of prevClient) {
    seen.add(clientRow.id)
    const prevRow = prevServerById.get(clientRow.id)
    const nextRow = nextServerById.get(clientRow.id)
    const edited = appSecretRowIsEdited(prevRow, clientRow)

    if (!edited) {
      // Untouched rows deleted upstream simply disappear
      if (nextRow) merged.push(nextRow)
      continue
    }

    const envs = environments.map((env) => {
      const clientEntry = entryFor(clientRow, env.id!)
      const nextEntry = entryFor(nextRow, env.id!)
      const entryEdited = !envSecretsEqual(
        entryFor(prevRow, env.id!)?.secret,
        clientEntry?.secret
      )
      return {
        env: nextEntry?.env ?? clientEntry?.env ?? env,
        secret: (entryEdited ? clientEntry?.secret : nextEntry?.secret) ?? null,
      }
    })

    const keyEdited = !prevRow || prevRow.key !== clientRow.key
    merged.push({
      ...clientRow,
      key: keyEdited ? clientRow.key : (nextRow?.key ?? clientRow.key),
      envs,
    })
  }

  for (const row of nextServer) if (!seen.has(row.id)) merged.push(row)

  return merged
}

type ServerIndex = {
  rows: Map<string, AppSecret>
  secrets: Map<string, SecretType>
  /** The row each server secret is in */
  rowIdOf: Map<string, string>
}

// Kept per snapshot: aligning runs on every keystroke
const serverIndexes = new WeakMap<AppSecret[], ServerIndex>()

const serverIndex = (server: AppSecret[]): ServerIndex => {
  let index = serverIndexes.get(server)
  if (!index) {
    index = { rows: new Map(), secrets: new Map(), rowIdOf: new Map() }
    for (const row of server) {
      index.rows.set(row.id, row)
      for (const { secret } of row.envs) {
        if (!secret) continue
        index.secrets.set(secret.id, secret)
        index.rowIdOf.set(secret.id, row.id)
      }
    }
    serverIndexes.set(server, index)
  }
  return index
}

/** Server copies follow their values to the client row holding them, as when a discarded rename splits a key */
export const alignServerRows = (server: AppSecret[], client: AppSecret[]): AppSecret[] => {
  if (client === server) return server
  const { rows, rowIdOf } = serverIndex(server)

  const movedTo = new Map<string, string>()
  for (const row of client) {
    if (rows.get(row.id) === row) continue
    for (const { secret } of row.envs) {
      const home = secret && rowIdOf.get(secret.id)
      if (home && home !== row.id) movedTo.set(secret!.id, row.id)
    }
  }
  if (movedTo.size === 0) return server

  const regrouped = new Set(movedTo.values())
  for (const secretId of movedTo.keys()) regrouped.add(rowIdOf.get(secretId)!)

  const aligned: AppSecret[] = []
  const rebuilt = new Map<string, AppSecret>()
  for (const row of server) {
    if (!regrouped.has(row.id)) {
      aligned.push(row)
      continue
    }
    for (const entry of row.envs) {
      if (!entry.secret) continue
      const id = movedTo.get(entry.secret.id) ?? row.id
      let target = rebuilt.get(id)
      if (!target) {
        target = { ...row, id, envs: row.envs.map(({ env }) => ({ env, secret: null })) }
        rebuilt.set(id, target)
        aligned.push(target)
      }
      target.envs = target.envs.map((slot) => (slot.env.id === entry.env.id ? entry : slot))
    }
  }
  return aligned
}

type NewRowId = () => string
const randomRowId: NewRowId = () => crypto.randomUUID()

const rowPath = (row: AppSecret) => row.path ?? '/'

const withSecret = (row: AppSecret, envId: string, secret: SecretType | null): AppSecret => ({
  ...row,
  envs: row.envs.map((entry) => (entry.env.id === envId ? { ...entry, secret } : entry)),
})

const secretPath = (secret: SecretType) => secret.path || '/'

/** A value sits in its row when both its key and its folder are the row's */
const inPlace = (row: AppSecret, secret: SecretType) =>
  secret.key === row.key && secretPath(secret) === rowPath(row)

/** Moves values whose key or folder isn't their row's to a row that matches, so no row mixes two */
const settleRows = (
  rows: AppSecret[],
  rowIds: Iterable<string>,
  server: ServerIndex,
  newRowId: NewRowId
) => {
  const settled = rows.slice()
  const touched = new Set<string>()
  const serverSpotOf = (secret: SecretType | null) => {
    const deployed = secret && server.secrets.get(secret.id)
    return deployed ? `${secretPath(deployed)}\n${deployed.key}` : undefined
  }

  for (const id of rowIds) {
    const at = settled.findIndex((row) => row.id === id)
    const source = settled[at]
    const strays = source?.envs.filter(({ secret }) => secret && !inPlace(source, secret)) ?? []
    if (strays.length === 0) continue
    touched.add(source.id)

    const fits = (row: AppSecret, secret: SecretType) => row.id !== source.id && inPlace(row, secret)
    const lead = strays[0].secret!
    const allLeave =
      strays.length === source.envs.filter((entry) => entry.secret).length &&
      strays.every(({ secret }) => secret!.key === lead.key && secretPath(secret!) === secretPath(lead))
    // Nothing stays behind and no other row is where they're going: the row itself goes
    if (allLeave && !settled.some((row) => fits(row, lead))) {
      settled[at] = { ...source, key: lead.key, path: secretPath(lead) }
      continue
    }

    settled[at] = {
      ...source,
      envs: source.envs.map((entry) => (strays.includes(entry) ? { ...entry, secret: null } : entry)),
    }
    for (const { env, secret } of strays) {
      const serverSpot = serverSpotOf(secret)
      let to = settled.findIndex(
        (row) =>
          fits(row, secret!) &&
          !entryFor(row, env.id!)?.secret &&
          // One server row's values per row, so its server copy has a single key and folder to compare with
          row.envs.every((other) => {
            const otherSpot = serverSpotOf(other.secret)
            return !otherSpot || !serverSpot || otherSpot === serverSpot
          })
      )
      if (to === -1) {
        to = settled.findIndex((row) => row.id === source.id) + 1
        settled.splice(to, 0, {
          id: newRowId(),
          key: secret!.key,
          path: secretPath(secret!),
          envs: source.envs.map((entry) => ({ env: entry.env, secret: null })),
        })
      }
      settled[to] = withSecret(settled[to], env.id!, secret)
      touched.add(settled[to].id)
    }
  }
  return { rows: settled, touched }
}

/** Drops rows a change left empty, and hands a row its server copy back once nothing in it differs */
const tidyRows = (rows: AppSecret[], touched: ReadonlySet<string>, server: ServerIndex) => {
  const kept = rows.filter((row) => !touched.has(row.id) || row.envs.some((entry) => entry.secret))
  return kept.map((row) => {
    if (!touched.has(row.id)) return row
    const held = row.envs.find(({ secret }) => secret && server.rowIdOf.has(secret.id))?.secret
    const serverRow = held && server.rows.get(server.rowIdOf.get(held.id)!)
    const pristine =
      serverRow &&
      serverRow.key === row.key &&
      rowPath(serverRow) === rowPath(row) &&
      serverRow.envs.length === row.envs.length &&
      serverRow.envs.every((entry) =>
        envSecretsEqual(entry.secret, entryFor(row, entry.env.id!)?.secret)
      ) &&
      !kept.some((other) => other !== row && other.id === serverRow.id)
    return pristine ? serverRow : row
  })
}

const staleIn =
  (aligned: ReadonlyMap<string, AppSecret>, row: AppSecret, match: (entry: EnvEntry) => boolean) =>
  (entry: EnvEntry) =>
    match(entry) &&
    !envSecretsEqual(entryFor(aligned.get(row.id), entry.env.id!)?.secret, entry.secret)

const alignedById = (server: AppSecret[], client: AppSecret[]) =>
  new Map(alignServerRows(server, client).map((row) => [row.id, row]))

/** Puts matching env values back as deployed; a rename or move put back in only some envs splits its row in two */
export const revertAppSecretEntries = (
  client: AppSecret[],
  server: AppSecret[],
  match: (entry: EnvEntry) => boolean,
  newRowId: NewRowId = randomRowId
): AppSecret[] => {
  const aligned = alignedById(server, client)
  const touched = new Set<string>()
  const displaced = new Set<string>()

  const reverted = client.map((row) => {
    const stale = staleIn(aligned, row, match)
    if (!row.envs.some(stale)) return row
    touched.add(row.id)
    return {
      ...row,
      envs: row.envs.map((entry) => {
        if (!stale(entry)) return entry
        const secret = entryFor(aligned.get(row.id), entry.env.id!)?.secret ?? null
        if (secret && !inPlace(row, secret)) displaced.add(row.id)
        return { ...entry, secret }
      }),
    }
  })

  const index = serverIndex(server)
  const settled = settleRows(reverted, displaced, index, newRowId)
  return tidyRows(settled.rows, new Set([...touched, ...settled.touched]), index)
}

/** A value as it was before a discard, and where its row sat */
export type DiscardedEntry = { row: AppSecret; index: number; envId: string }

/** What a discard is about to put back, kept so it can be undone */
export const staleAppSecretEntries = (
  client: AppSecret[],
  server: AppSecret[],
  match: (entry: EnvEntry) => boolean
): DiscardedEntry[] => {
  const aligned = alignedById(server, client)
  return client.flatMap((row, index) =>
    row.envs
      .filter(staleIn(aligned, row, match))
      .map((entry) => ({ row, index, envId: entry.env.id! }))
  )
}

/** Undoes a discard: each value comes back as it was, in the row of its key */
export const restoreAppSecretEntries = (
  client: AppSecret[],
  server: AppSecret[],
  discarded: DiscardedEntry[],
  newRowId: NewRowId = randomRowId
): AppSecret[] => {
  const rows = client.slice()
  const touched = new Set<string>()

  for (const { row: before, index: wasAt, envId } of discarded) {
    const secret = entryFor(before, envId)?.secret
    if (!secret) continue
    // Its deployed copy, wherever the discard left it; a new value was dropped, maybe with its row
    let to = rows.findIndex((row) => entryFor(row, envId)?.secret?.id === secret.id)
    if (to === -1)
      to = rows.findIndex((row) => row.id === before.id && !entryFor(row, envId)?.secret)
    if (to === -1) {
      to = Math.min(wasAt, rows.length)
      rows.splice(to, 0, {
        ...before,
        id: rows.some((row) => row.id === before.id) ? newRowId() : before.id,
        envs: before.envs.map((entry) => ({ env: entry.env, secret: null })),
      })
    }
    rows[to] = withSecret(rows[to], envId, secret)
    touched.add(rows[to].id)
  }

  const index = serverIndex(server)
  const settled = settleRows(rows, touched, index, newRowId)
  return tidyRows(settled.rows, new Set([...touched, ...settled.touched]), index)
}

/** What an import brings to one env */
export type ImportEnvOptions = { withValues: boolean; withComments: boolean }

/**
 * Merges imported rows into the editor's copy at `path`: a key that is already there takes the
 * imported value and comment in each env, and a new key becomes a new row.
 */
export const mergeImportedRows = (
  current: AppSecret[],
  imported: AppSecret[],
  environments: EnvironmentType[],
  path: string,
  options: Record<string, ImportEnvOptions> = {},
  server: AppSecret[] = [],
  newRowId: NewRowId = randomRowId
): AppSecret[] => {
  // A key renamed with an env hidden is still the old key there. An import is matched per env on
  // the key each value is saved under, so such a value first leaves the row whose name it lacks.
  const incomingKeys = new Set(imported.map((row) => row.key))
  const mixed = current.filter(
    (row) =>
      rowPath(row) === path &&
      row.envs.some(
        ({ secret }) =>
          secret &&
          !inPlace(row, secret) &&
          (incomingKeys.has(row.key) || incomingKeys.has(secret.key))
      )
  )
  const rows =
    mixed.length > 0
      ? settleRows(
          current,
          mixed.map((row) => row.id),
          serverIndex(server),
          newRowId
        ).rows
      : current

  // Imports land in one folder, so only its keys can be overwritten
  const byKey = new Map(
    rows.filter((row) => (row.path ?? '/') === path).map((row) => [row.key, row])
  )
  const updated = new Map<string, AppSecret>()
  const added: AppSecret[] = []

  for (const importedRow of imported) {
    const existing = byKey.get(importedRow.key)
    const envs = environments.map((env) => {
      const current = entryFor(existing, env.id)
      const incoming = entryFor(importedRow, env.id)?.secret
      if (!incoming) return current ?? { env, secret: null }
      if (current?.secret) {
        // An env that takes keys only, or a line with no comment, has nothing to replace what is saved
        const { withValues = true, withComments = true } = options[env.id] ?? {}
        return {
          ...current,
          secret: {
            ...current.secret,
            value: withValues ? incoming.value : current.secret.value,
            comment: withComments && incoming.comment ? incoming.comment : current.secret.comment,
          },
        }
      }
      return { env, secret: { ...incoming, key: importedRow.key, environment: env, path } }
    })

    if (existing) updated.set(existing.id, { ...existing, envs })
    else added.push({ ...importedRow, path, envs })
  }

  return [...rows.map((row) => updated.get(row.id) ?? row), ...added]
}

/** Sends the rows' values in the given envs to another folder; values that stay split the row in two */
export const moveAppSecretRows = (
  client: AppSecret[],
  server: AppSecret[],
  rowIds: ReadonlySet<string>,
  path: string,
  envIds: ReadonlySet<string>,
  newRowId: NewRowId = randomRowId
): AppSecret[] => {
  const moved = client.map((row) =>
    rowIds.has(row.id)
      ? {
          ...row,
          envs: row.envs.map((entry) =>
            // A rotation keeps its secrets where it was set up
            entry.secret && envIds.has(entry.env.id!) && !entry.secret.rotatingSecretId
              ? { ...entry, secret: { ...entry.secret, path } }
              : entry
          ),
        }
      : row
  )
  const index = serverIndex(server)
  const settled = settleRows(moved, rowIds, index, newRowId)
  return tidyRows(settled.rows, new Set([...rowIds, ...settled.touched]), index)
}

/** What the values of some rows have in common in the given envs, for acting on the rows together */
export const selectionTraits = (
  rows: AppSecret[],
  rowIds: ReadonlySet<string>,
  envIds: ReadonlySet<string>
) => {
  const types = new Set<ApiSecretTypeChoices>()
  const tagCounts = new Map<string, number>()
  let values = 0
  for (const row of rows) {
    if (!rowIds.has(row.id)) continue
    for (const { env, secret } of row.envs) {
      if (!secret || !envIds.has(env.id!)) continue
      values += 1
      types.add(secret.type)
      for (const tag of secret.tags ?? []) tagCounts.set(tag.id, (tagCounts.get(tag.id) ?? 0) + 1)
    }
  }
  return {
    /** The type every value has, if they agree */
    type: types.size === 1 ? [...types][0] : null,
    /** Whether a tag is on every value, on some, or on none */
    tagState: (tagId: string): 'all' | 'some' | 'none' => {
      const held = tagCounts.get(tagId) ?? 0
      return held === 0 ? 'none' : held === values ? 'all' : 'some'
    },
  }
}

/**
 * The type a key's new value starts as: the one its values share in every env, hidden ones too.
 * A secret when they differ, or it has none.
 */
export const sharedValueType = (row: AppSecret): ApiSecretTypeChoices => {
  const types = new Set(
    row.envs.flatMap((entry) =>
      entry.secret ? [entry.secret.type ?? ApiSecretTypeChoices.Secret] : []
    )
  )
  return types.size === 1 ? [...types][0] : ApiSecretTypeChoices.Secret
}

/** A tag on one or more of a key's values, and the envs that hold it */
export type TagAcross = { tag: SecretTagType; envIds: string[] }

/** Every tag on the values given, in the order first met, each with the envs that hold it */
export const tagsAcross = (values: { envId: string; tags: SecretTagType[] }[]): TagAcross[] => {
  const byId = new Map<string, TagAcross>()
  for (const { envId, tags } of values) {
    for (const tag of tags) {
      const held = byId.get(tag.id)
      if (!held) byId.set(tag.id, { tag, envIds: [envId] })
      else if (!held.envIds.includes(envId)) held.envIds.push(envId)
    }
  }
  return [...byId.values()]
}

/** Each env's tags with one tag added where it's missing, or taken off every env */
export const withTagAcross = (
  byEnv: Record<string, SecretTagType[]>,
  tag: SecretTagType,
  add: boolean
): Record<string, SecretTagType[]> =>
  Object.fromEntries(
    Object.entries(byEnv).map(([envId, tags]) => {
      const held = tags.some((t) => t.id === tag.id)
      if (add) return [envId, held ? tags : [...tags, tag]]
      return [envId, held ? tags.filter((t) => t.id !== tag.id) : tags]
    })
  )

/** The tags a key's new value starts with: those on every value it has, hidden envs too */
export const sharedTags = (row: AppSecret): SecretTagType[] => {
  const values = row.envs.flatMap((entry) =>
    entry.secret ? [{ envId: entry.env.id!, tags: entry.secret.tags ?? [] }] : []
  )
  return tagsAcross(values)
    .filter((across) => across.envIds.length === values.length)
    .map((across) => across.tag)
}

/** The comment a key's new value starts with: the one its values share, hidden envs too. None when they differ */
export const sharedComment = (row: AppSecret): string => {
  const comments = new Set(
    row.envs.flatMap((entry) => (entry.secret ? [entry.secret.comment ?? ''] : []))
  )
  return comments.size === 1 ? [...comments][0] : ''
}

/** What a deploy sent, kept until a snapshot shows it */
export type DeployedChanges = {
  createdIds: string[]
  deletedIds: string[]
  /** Each edited secret's updatedAt from before the deploy */
  editedAt: ReadonlyMap<string, string | null | undefined>
}

/** Whether a snapshot was read after the deploy: an older one can be published again while the fresh one loads */
export const snapshotHasDeploy = (snapshot: AppSecret[], deployed: DeployedChanges): boolean => {
  const secrets = new Map<string, SecretType>()
  for (const row of snapshot)
    for (const { secret } of row.envs) if (secret) secrets.set(secret.id, secret)
  if (!deployed.createdIds.every((id) => secrets.has(id))) return false
  if (deployed.deletedIds.some((id) => secrets.has(id))) return false
  for (const [id, before] of deployed.editedAt) {
    const secret = secrets.get(id)
    if (secret && before != null && secret.updatedAt === before) return false
  }
  return true
}

export type DeployWait = {
  /** How long one read may take before another is sent */
  answersWithin: number
  /** The pause before a read that failed, or went unanswered, is sent again */
  retryAfter: number
  /** Told once, when a read first fails or goes unanswered */
  onUnread?: () => void
  /** Aborted when the page is left: nobody is waiting any more */
  signal?: AbortSignal
}

/** How the wait ended: the snapshot with the deploy landed, the page was left, or the saved rows were read */
export type DeployReadBack<Rows> = 'landed' | 'left' | { saved: Rows }

/**
 * Reads the saved secrets again after a deploy. `read` resolves with rows that were read after
 * it and have been decrypted: only those may be edited next. A read that fails, or isn't answered
 * in time, is sent again for as long as it takes: until one comes back the rows on the page are
 * from before the deploy, and the caller keeps them from being edited.
 */
export const readBackDeploy = async <Rows>(
  read: () => Promise<Rows>,
  landed: Promise<unknown>,
  { answersWithin, retryAfter, onUnread, signal }: DeployWait
): Promise<DeployReadBack<Rows>> => {
  const timers = new Set<ReturnType<typeof setTimeout>>()
  const after = <T>(ms: number, outcome: T) =>
    new Promise<T>((resolve) => timers.add(setTimeout(() => resolve(outcome), ms)))
  const shown = landed.then(() => 'landed' as const)
  const left = new Promise<'left'>((resolve) => {
    if (signal?.aborted) resolve('left')
    signal?.addEventListener('abort', () => resolve('left'), { once: true })
  })
  try {
    for (let told = false; ; told = true) {
      const answer = await Promise.race([
        shown,
        left,
        read().then(
          (saved) => ({ saved }),
          () => 'unread' as const
        ),
        after(answersWithin, 'unread' as const),
      ])
      if (answer !== 'unread') return answer
      if (!told) onUnread?.()
      const next = await Promise.race([shown, left, after(retryAfter, 'again' as const)])
      if (next !== 'again') return next
    }
  } finally {
    timers.forEach(clearTimeout)
  }
}

/** React keys for a deployed snapshot's rows: each takes over from the client row it replaces, keeping its DOM */
export const carryRowKeys = (
  before: AppSecret[],
  after: AppSecret[],
  keyOf: (rowId: string) => string
): Map<string, string> => {
  const spot = (row: AppSecret) => `${rowPath(row)}\n${row.key}`
  const previous = new Map(before.map((row) => [spot(row), keyOf(row.id)]))
  const carried = new Map<string, string>()
  const taken = new Set<string>()
  for (const row of after) {
    const key = previous.get(spot(row)) ?? row.id
    // Two rows after one key: let them all remount rather than share it
    if (taken.has(key)) return new Map()
    taken.add(key)
    if (key !== row.id) carried.set(row.id, key)
  }
  return carried
}

// `:` and `#` shape a row id, so a folder or key that holds one is written escaped
const idPart = (part: string) => part.replace(/[%:#]/g, encodeURIComponent)

/**
 * Builds one row per (folder path, key) across environments. A key that
 * appears more than once at a path in one env gets extra rows (`<id>#2`, ...)
 * so duplicates stay visible and fixable instead of being silently dropped.
 */
export const buildAppSecretRows = (
  appId: string,
  envSecrets: { env: Partial<EnvironmentType>; secrets: SecretType[] }[]
): AppSecret[] => {
  const rows = new Map<string, AppSecret>()

  envSecrets.forEach(({ env, secrets }, envIndex) => {
    const occurrences = new Map<string, number>()
    for (const secret of secrets) {
      const path = secret.path || '/'
      const slot = `${path}\u0000${secret.key}`
      const n = (occurrences.get(slot) ?? 0) + 1
      occurrences.set(slot, n)
      const base = `${appId}:${idPart(path)}:${idPart(secret.key)}`
      const id = n === 1 ? base : `${base}#${n}`

      let row = rows.get(id)
      if (!row) {
        row = {
          id,
          key: secret.key,
          path,
          envs: envSecrets.map((entry) => ({ env: entry.env, secret: null })),
        }
        rows.set(id, row)
      }
      row.envs[envIndex] = { env, secret }
    }
  })

  return Array.from(rows.values())
}

/** One SecretType per env value, carrying its env and its own (possibly renamed) key */
export const flattenAppSecrets = (rows: AppSecret[]): SecretType[] =>
  rows.flatMap((row) =>
    row.envs
      .filter((entry) => entry.secret !== null)
      .map((entry) => ({
        ...entry.secret!,
        key: entry.secret!.key || row.key,
        environment: entry.env as EnvironmentType,
      }))
  )

/** Ids of rows whose key collides with another row's key at the same path in one env */
/** A key a dynamic secret maps in one env and folder */
export type DynamicKeySlot = { envId: string; path: string; key: string }

const keySlot = (envId: string, path: string, key: string) => `${envId}\u0000${path}\u0000${key}`

/** Dynamic secrets' key names count too: they share the env's namespace */
export const duplicateKeyRowIds = (
  rows: AppSecret[],
  dynamicKeys: DynamicKeySlot[] = []
): Set<string> => {
  const dynamicSlots = new Set(dynamicKeys.map(({ envId, path, key }) => keySlot(envId, path, key)))
  const byEnvKey = new Map<string, string[]>()
  for (const row of rows) {
    for (const entry of row.envs) {
      const secret = entry.secret as SecretWithFlags | null
      if (!secret || secret.stagedForDelete || !entry.env.id) continue
      const key = secret.key || row.key
      if (!key) continue
      const slot = keySlot(entry.env.id, secret.path || row.path || '/', key)
      const ids = byEnvKey.get(slot)
      if (ids) ids.push(row.id)
      else byEnvKey.set(slot, [row.id])
    }
  }

  const duplicates = new Set<string>()
  for (const [slot, ids] of byEnvKey)
    if (ids.length > 1 || dynamicSlots.has(slot)) ids.forEach((id) => duplicates.add(id))
  return duplicates
}

/**
 * A key the deploy itself would repeat: a value that is new to its env and folder under that
 * key (added, renamed or moved there) while another value, or a dynamic secret, has it.
 * A repeat the saved copy already holds is left for whoever opens it to fix.
 */
export const repeatedKeyToFix = (
  rows: AppSecret[],
  savedRows: AppSecret[],
  dynamicKeys: DynamicKeySlot[] = []
): { key: string; path: string } | null => {
  const dynamicSlots = new Set(dynamicKeys.map(({ envId, path, key }) => keySlot(envId, path, key)))
  const slotOf = (row: AppSecret, envId: string, secret: SecretType) =>
    keySlot(envId, secret.path || row.path || '/', secret.key || row.key)
  const savedSlots = new Map<string, string>()
  for (const row of savedRows)
    for (const { env, secret } of row.envs)
      if (secret && env.id) savedSlots.set(secret.id, slotOf(row, env.id, secret))

  const held = new Map<string, { key: string; path: string; values: number; arrived: boolean }>()
  for (const row of rows) {
    for (const entry of row.envs) {
      const secret = entry.secret as SecretWithFlags | null
      if (!secret || secret.stagedForDelete || !entry.env.id) continue
      const key = secret.key || row.key
      if (!key) continue
      const slot = slotOf(row, entry.env.id, secret)
      const at = held.get(slot) ?? {
        key,
        path: secret.path || row.path || '/',
        values: 0,
        arrived: false,
      }
      at.values += 1
      if (savedSlots.get(secret.id) !== slot) at.arrived = true
      held.set(slot, at)
    }
  }

  for (const [slot, at] of held)
    if (at.arrived && (at.values > 1 || dynamicSlots.has(slot)))
      return { key: at.key, path: at.path }
  return null
}

/**
 * The keys one env holds in a copy of the rows, each with its folder: what a reference into that
 * env can point at. A value staged for deletion is left out, and so is a row with no key yet.
 */
export const referenceKeysOf = (rows: AppSecret[], envId: string): KeyAt[] =>
  rows.flatMap((row) => {
    const secret = entryFor(row, envId)?.secret as SecretWithFlags | null | undefined
    const key = secret ? secret.key || row.key : ''
    return secret && key !== '' && !secret.stagedForDelete
      ? [{ path: secret.path || row.path || '/', key }]
      : []
  })

type KeyStates = { states: Map<string, KeyState>; envIds: Set<string> }

/** Where each key is in one copy of the rows, by env and folder */
const keyStatesOf = (rows: AppSecret[]): KeyStates => {
  const states = new Map<string, KeyState>()
  const envIds = new Set<string>()
  for (const row of rows) {
    for (const { env, secret } of row.envs) {
      // The value's own key and folder: an env that isn't shown keeps its own when a row is
      // renamed or moved
      const key = secret ? secret.key || row.key : ''
      if (!secret || key === '' || !env.id) continue
      envIds.add(env.id)
      const slot = keySlot(env.id, secret.path || row.path || '/', key)
      const deleted = (secret as SecretWithFlags).stagedForDelete
      if (!deleted || !states.has(slot)) states.set(slot, deleted ? 'deleted' : 'present')
    }
  }
  return { states, envIds }
}

const keyStateAt =
  ({ states }: KeyStates, envIds: Set<string>): NonNullable<ReferenceContext['keyStateAt']> =>
  (envId, path, key) =>
    envId && envIds.has(envId) ? states.get(keySlot(envId, path, key)) ?? 'missing' : undefined

/**
 * The broken references to ask about before a deploy: every one in the rows it changes
 * (values in `envIds`), and elsewhere the ones it breaks itself, by deleting, renaming or
 * moving what they point to. One that was broken already and isn't touched stays quiet.
 * `savedRows` is the saved copy, its rows carrying the ids of the rows that hold their values.
 */
export const deployReferenceErrors = (
  rows: AppSecret[],
  savedRows: AppSecret[],
  envIds: Set<string>,
  context: ReferenceContext
): ReferenceValidationError[] => {
  const savedById = new Map(savedRows.map((row) => [row.id, row]))
  const active = rows.filter((row) =>
    row.envs.some((entry) => entry.secret && !(entry.secret as SecretWithFlags).stagedForDelete)
  )
  const current = keyStatesOf(rows)
  const saved = keyStatesOf(savedRows)
  // Both copies answer for the same envs, so only a changed target reads as newly broken
  const held = new Set([...current.envIds, ...saved.envIds])
  const now = { ...context, keyStateAt: keyStateAt(current, held) }
  const before = { ...context, keyStateAt: keyStateAt(saved, held) }
  // A reference resolves by the env its value is in and its own text, whichever row holds it
  const idOf = (error: ReferenceValidationError) => `${error.envName}\u0000${error.reference}`
  const inRow = (error: ReferenceValidationError) => `${error.secretKey}\u0000${idOf(error)}`

  const edited = active
    .filter((row) => appSecretRowIsEdited(savedById.get(row.id), row))
    .map((row) => ({ ...row, envs: row.envs.filter((entry) => envIds.has(entry.env.id!)) }))
  const inEdited = validateSecretReferences(edited, now)

  const brokenBefore = new Set(validateSecretReferences(active, before).map(idOf))
  const reported = new Set(inEdited.map(inRow))
  const newlyBroken = validateSecretReferences(active, now).filter(
    (error) => !brokenBefore.has(idOf(error)) && !reported.has(inRow(error))
  )
  return [...inEdited, ...newlyBroken]
}

/**
 * What exporting the selected rows writes for one env, as deployed: the secrets, a key two of
 * them share (a .env holds a key once), and the ids whose values the file reveals.
 */
export const selectionExport = (savedRows: (AppSecret | undefined)[], envId: string) => {
  const secrets = savedRows.flatMap((row) => {
    const secret = entryFor(row, envId)?.secret
    return secret ? [{ ...secret, key: secret.key || row!.key }] : []
  })
  const keys = secrets.map((secret) => secret.key)
  return {
    secrets,
    repeatedKey: keys.find((key, at) => keys.indexOf(key) !== at) ?? null,
    // A sealed value never reaches the browser, so exporting its key reads nothing
    readIds: secrets
      .filter((secret) => secret.type !== ApiSecretTypeChoices.Sealed)
      .map((secret) => secret.id),
  }
}

export const folderFullPath = (folder: { name: string; path: string }) =>
  `${folder.path === '/' ? '' : folder.path}/${folder.name}`

export const parentPath = (path: string) => path.slice(0, path.lastIndexOf('/')) || '/'

/**
 * The folders a search shows under `root`: those on the way to a match, opened, and those
 * named like the search text, with the way to them opened too.
 */
export const searchedFolders = <F extends { name: string; path: string }>(
  folders: F[],
  matchPaths: string[],
  nameTokens: string[] | null,
  root: string
): { folders: F[]; open: Set<string> } => {
  const leading = new Set<string>()
  const addAncestors = (path: string) => {
    for (let p = path; p !== root && p !== '/'; p = parentPath(p)) leading.add(p)
  }
  matchPaths.forEach(addAncestors)
  const named = new Set(
    nameTokens
      ? folders.filter((folder) =>
          nameTokens.every((token) => folder.name.toLowerCase().includes(token))
        )
      : []
  )
  named.forEach((folder) => addAncestors(folder.path))
  return {
    folders: folders.filter((folder) => named.has(folder) || leading.has(folderFullPath(folder))),
    open: leading,
  }
}

export type RowListItem =
  | { kind: 'single'; secret: AppSecret }
  | { kind: 'group'; groupKey: string; rotatingSecretIds: string[]; appSecrets: AppSecret[] }

/**
 * Groups rows that belong to the same rotating secret(s) — connected through a
 * shared rotatingSecretId in any of the given envs — keeping the input order.
 * A group appears where its first member would have.
 */
export const groupRotatingRows = (rows: AppSecret[], envIds: Set<string>): RowListItem[] => {
  type Group = { rowIds: Set<string>; rotatingIds: Set<string> }
  const groupOfRow = new Map<string, Group>()
  const groupOfRotating = new Map<string, Group>()

  for (const row of rows) {
    const rotatingIds = new Set<string>()
    for (const entry of row.envs) {
      const id = envIds.has(entry.env.id!) ? entry.secret?.rotatingSecretId : null
      if (id) rotatingIds.add(id)
    }
    if (rotatingIds.size === 0) continue

    // Union with every group this row touches
    const touched = new Set<Group>()
    for (const id of rotatingIds) {
      const group = groupOfRotating.get(id)
      if (group) touched.add(group)
    }
    const [group = { rowIds: new Set<string>(), rotatingIds: new Set<string>() }, ...others] = [
      ...touched,
    ]
    for (const other of others) {
      for (const id of other.rowIds) {
        group.rowIds.add(id)
        groupOfRow.set(id, group)
      }
      for (const id of other.rotatingIds) {
        group.rotatingIds.add(id)
        groupOfRotating.set(id, group)
      }
    }
    group.rowIds.add(row.id)
    groupOfRow.set(row.id, group)
    for (const id of rotatingIds) {
      group.rotatingIds.add(id)
      groupOfRotating.set(id, group)
    }
  }

  const items: RowListItem[] = []
  const emitted = new Set<string>()
  for (const row of rows) {
    if (emitted.has(row.id)) continue
    const group = groupOfRow.get(row.id)
    if (!group) {
      items.push({ kind: 'single', secret: row })
      emitted.add(row.id)
      continue
    }
    const members = rows.filter((candidate) => group.rowIds.has(candidate.id))
    members.forEach((member) => emitted.add(member.id))
    items.push({
      kind: 'group',
      groupKey: [...group.rotatingIds].sort().join(','),
      rotatingSecretIds: [...group.rotatingIds],
      appSecrets: members,
    })
  }
  return items
}

/**
 * Where a rotating group is set up, by env: its own rotations (the shown envs', once loaded),
 * then the rotation that owns its keys in each hidden env, which is no gap to set up either.
 * Hidden envs wait for its own: alone, they would offer set-up where those are still loading.
 */
export const rotationSourceByEnv = (
  own: ReadonlyMap<string, string>,
  rows: AppSecret[],
  shownEnvIds: ReadonlySet<string>
): Map<string, string> => {
  const byEnv = new Map(own)
  if (own.size === 0) return byEnv
  for (const row of rows)
    for (const entry of row.envs) {
      const envId = entry.env.id!
      const id = entry.secret?.rotatingSecretId
      if (id && !shownEnvIds.has(envId) && !byEnv.has(envId)) byEnv.set(envId, id)
    }
  return byEnv
}

type KeyMapEntry = { id?: string | null; keyName?: string | null } | null

/** A dynamic secret across envs: the envs whose own has its name and folder, and maps its keys */
export type DynamicSecretGroup<Env, Ds> = {
  id: string
  name: string
  path: string
  /** The keys a lease returns, the same in every env it's set up in */
  keyNames: string[]
  envs: { env: Env; dynamicSecret: Ds | null }[]
  /** Envs whose own of this name and folder maps other keys: a group of its own lists it */
  otherKeysEnvIds: string[]
}

/**
 * One group per dynamic secret name, folder and key map, in the order the envs first hold them.
 * Each env names the keys its lease returns: envs mapping other keys under the same name get a
 * group of their own, and neither offers set-up in the other's envs, as a folder holds one
 * dynamic secret of a name.
 */
export const groupDynamicSecrets = <
  Env extends { id: string },
  Ds extends { name: string; path: string; keyMap?: KeyMapEntry[] | null },
>(
  idPrefix: string,
  environments: Env[],
  dynamicSecretsIn: (env: Env) => Ds[]
): DynamicSecretGroup<Env, Ds>[] => {
  const keyMapOf = (ds: Ds) =>
    (ds.keyMap ?? [])
      .flatMap((key) => (key ? [`${key.id ?? ''}:${key.keyName ?? ''}`] : []))
      .sort()
      .join('\n')
  // By name and folder, then key map, then env
  const bySlot = new Map<string, Map<string, Map<string, Ds>>>()
  for (const env of environments)
    for (const ds of dynamicSecretsIn(env)) {
      const slot = `${ds.name}::${ds.path}`
      const byKeyMap = bySlot.get(slot) ?? new Map<string, Map<string, Ds>>()
      bySlot.set(slot, byKeyMap)
      const keyMap = keyMapOf(ds)
      const byEnv = byKeyMap.get(keyMap) ?? new Map<string, Ds>()
      byKeyMap.set(keyMap, byEnv)
      if (!byEnv.has(env.id)) byEnv.set(env.id, ds)
    }

  return [...bySlot].flatMap(([slot, byKeyMap]) => {
    const groups = [...byKeyMap.values()]
    return groups.map((byEnv, at) => {
      const first = byEnv.values().next().value as Ds
      return {
        // The first keeps the id the name and folder alone gave
        id: at === 0 ? `${idPrefix}-${slot}` : `${idPrefix}-${slot}#${at + 1}`,
        name: first.name,
        path: first.path,
        keyNames: [
          ...new Set((first.keyMap ?? []).flatMap((key) => (key?.keyName ? [key.keyName] : []))),
        ],
        envs: environments.map((env) => ({ env, dynamicSecret: byEnv.get(env.id) ?? null })),
        otherKeysEnvIds: groups.flatMap((other) => (other === byEnv ? [] : [...other.keys()])),
      }
    })
  })
}
