/**
 * The typed action a change request can carry. Everything on a request is data an Agent
 * wrote or the server derived, so each reader checks shapes.
 */

import {
  describeHttpHost,
  isCustomConnection,
  parseHttpDefinition,
  type HttpDefinition,
} from '@/utils/agents/httpDefinition'
import {
  HTTP_METHODS,
  OPERATION_CLASSES,
  pathProblem,
  readPolicy,
  readTemporaryAllows,
  type AccessPolicy,
  type OperationClass,
  type PolicyMatch,
  type TemporaryAllow,
} from '@/utils/agents/accessPolicy'
import {
  APP_CLASSES,
  WRITE_CLASSES,
  isAppConnection,
  listWords,
  readAppRef,
  readAppVisibility,
  readEnvironmentRefs,
  type AppAccessLevel,
  type AppVisibility,
  type AppClass,
  type AppRef,
  type EnvironmentRef,
} from '@/utils/agents/appAccess'

export const REQUEST_ACTION_VERSION = 1

export const REQUEST_ACTION_TYPES = {
  create: 'agent_connection.create',
  update: 'agent_connection.update',
  secretUpdate: 'agent_connection.secret_update',
  remove: 'agent_connection.remove',
  allow: 'agent_grant.allow',
  renew: 'agent_grant.renew',
  contextUpdate: 'agent_workflow.context_update',
  appAccess: 'agent_connection.app_access',
} as const

export type RequestActionType = (typeof REQUEST_ACTION_TYPES)[keyof typeof REQUEST_ACTION_TYPES]

export type ReviewSnapshot = {
  name: string
  definition: HttpDefinition | null
  /** The request carried a definition, but it could not be read. */
  definitionUnreadable?: boolean
  /** How long a new Connection's access was asked to last. */
  durationSeconds?: number
}

/** What an allow request would add: a class, or calls by method and path. */
export type AllowTarget = { class?: OperationClass; match?: PolicyMatch }

export type BlockedCall = {
  method: string
  host: string
  path: string
  class: string
}

/** A host an allow applies on: a host rule without its path. */
export type AllowHost = { match: 'exact' | 'suffix'; value: string; port?: number }

export type AllowReview = {
  connectionName: string
  policy: AccessPolicy | null
  temporaryAllows: TemporaryAllow[]
  allow: AllowTarget
  blockedCall: BlockedCall | null
  /** On a custom Connection: every host the allow applies on; null when not known. */
  hosts: AllowHost[] | null
  /** Whether the Connection covers the host the Agent named; null when that cannot be told. */
  blockedCallCovered: boolean | null
  durationSeconds: number | null
  /** On an app Connection: the app, its environments and the classes asked for. */
  app: AppRef | null
  environments: EnvironmentRef[]
  appClasses: AppClass[]
  /** What of the app the viewer may not see; `app` is null when it is restricted. */
  visibility: AppVisibility
}

/** Access to an app's secrets, as asked for. */
export type AppAccessReview = {
  app: AppRef | null
  environments: EnvironmentRef[]
  visibility: AppVisibility
  access: AppAccessLevel
  durationSeconds: number | null
  /** The Connection approval would reuse, whose rules then apply; null when one is created. */
  reuses: { connectionId: string; name: string } | null
}

export type RenewReview = {
  connectionName: string
  state: 'active' | 'expired' | 'revoked' | 'none'
  expiresAt: string | null
  /** When a member ended the grant, for a revoked one. */
  revokedAt: string | null
  /** The Connection's rules, which the renewed access runs under; null when it takes none. */
  policy: AccessPolicy | null
  durationSeconds: number | null
  /** On an app Connection: the app and the environments the renewed access reaches. */
  app: AppRef | null
  environments: EnvironmentRef[]
  /** What of the app the viewer may not see; `app` is null when it is restricted. */
  visibility: AppVisibility
}

export type ContextReview = { current: string; requested: string }

/** The Workflows granted a Connection that the viewer may see, and how many others are. */
export type GrantedWorkflows = {
  workflows: { name: string; agentName: string }[]
  hiddenCount: number
}

/** `name` is null when the viewer may not see that Connection. */
export type OverriddenRule = {
  name: string | null
  effect: 'block' | 'ask'
  classes: AppClass[]
  environments: EnvironmentRef[]
  hiddenEnvironmentCount: number
  rule: AllowTarget | null
  hosts: AllowHost[]
}

export type ActionReview = {
  type: RequestActionType
  title: string
  requiresSecret: boolean
  current: ReviewSnapshot | null
  requested: ReviewSnapshot | null
  /** On an update: every Workflow the change reaches; null when not shown to the viewer. */
  grantedWorkflows?: GrantedWorkflows | null
  overrides?: OverriddenRule[]
  allow?: AllowReview
  renew?: RenewReview
  context?: ContextReview
  appAccess?: AppAccessReview
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)

const KNOWN_TYPES = new Set<string>(Object.values(REQUEST_ACTION_TYPES))

export const requestActionType = (action: unknown): RequestActionType | null =>
  isRecord(action) && typeof action.type === 'string' && KNOWN_TYPES.has(action.type)
    ? (action.type as RequestActionType)
    : null

const readSnapshot = (value: unknown): ReviewSnapshot | null => {
  if (!isRecord(value)) return null
  const definition = parseHttpDefinition(value.definition)
  const carried = value.definition !== undefined && value.definition !== null
  return {
    name: typeof value.name === 'string' ? value.name : '',
    definition,
    ...(carried && !definition ? { definitionUnreadable: true } : {}),
    ...(typeof value.durationSeconds === 'number'
      ? { durationSeconds: value.durationSeconds }
      : {}),
  }
}

const seconds = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

export const readAllowTarget = (value: unknown): AllowTarget => {
  if (!isRecord(value)) return {}
  if (
    typeof value.class === 'string' &&
    (OPERATION_CLASSES as readonly string[]).includes(value.class)
  )
    return { class: value.class as OperationClass }
  if (isRecord(value.match)) {
    const match: PolicyMatch = {}
    if (Array.isArray(value.match.methods))
      match.methods = value.match.methods.filter(
        (method): method is string => typeof method === 'string'
      )
    if (typeof value.match.path === 'string') match.path = value.match.path
    return { match }
  }
  return {}
}

/** The call an Agent was refused, as it described it. Shown as text only. */
export const readBlockedCall = (value: unknown): BlockedCall | null => {
  if (!isRecord(value)) return null
  const text = (field: unknown) => (typeof field === 'string' ? field : '')
  return {
    method: text(value.method),
    host: text(value.host),
    path: text(value.path),
    class: text(value.class),
  }
}

/** The classes an allow on an app Connection names: `{classes}` or `{class}`. */
export const readAppClasses = (allow: unknown): AppClass[] => {
  if (!isRecord(allow)) return []
  const names = Array.isArray(allow.classes) ? allow.classes : [allow.class]
  return APP_CLASSES.filter((name) => names.includes(name))
}

const readAllowHosts = (value: unknown): AllowHost[] | null =>
  Array.isArray(value)
    ? value.flatMap((rule): AllowHost[] =>
        isRecord(rule) &&
        (rule.match === 'exact' || rule.match === 'suffix') &&
        typeof rule.value === 'string'
          ? [
              {
                match: rule.match,
                value: rule.value,
                ...(typeof rule.port === 'number' ? { port: rule.port } : {}),
              },
            ]
          : []
      )
    : null

const readAllowReview = (value: Record<string, unknown>): AllowReview => {
  const current = isRecord(value.current) ? value.current : null
  const requested = isRecord(value.requested) ? value.requested : {}
  const app = current ? readAppRef(current.app) : null
  const visibility = readAppVisibility(current)
  return {
    app,
    environments: current ? readEnvironmentRefs(current.environments) : [],
    visibility,
    appClasses: app || visibility.appRestricted ? readAppClasses(requested.allow) : [],
    connectionName: current && typeof current.name === 'string' ? current.name : '',
    policy: current ? readPolicy(current.policy) : null,
    temporaryAllows: current ? readTemporaryAllows(current.temporaryAllows) : [],
    allow: readAllowTarget(requested.allow),
    blockedCall: readBlockedCall(requested.blockedCall),
    hosts: current ? readAllowHosts(current.hosts) : null,
    blockedCallCovered:
      typeof current?.blockedCallCovered === 'boolean' ? current.blockedCallCovered : null,
    durationSeconds: seconds(requested.durationSeconds),
  }
}

const RENEW_STATES = ['active', 'expired', 'revoked', 'none'] as const

const readRenewReview = (value: Record<string, unknown>): RenewReview => {
  const current = isRecord(value.current) ? value.current : null
  const requested = isRecord(value.requested) ? value.requested : {}
  const state = current?.state
  return {
    connectionName: current && typeof current.name === 'string' ? current.name : '',
    state: (RENEW_STATES as readonly unknown[]).includes(state)
      ? (state as RenewReview['state'])
      : 'none',
    expiresAt: current && typeof current.expiresAt === 'string' ? current.expiresAt : null,
    revokedAt: current && typeof current.revokedAt === 'string' ? current.revokedAt : null,
    policy: current && isRecord(current.policy) ? readPolicy(current.policy) : null,
    durationSeconds: seconds(requested.durationSeconds),
    app: current ? readAppRef(current.app) : null,
    environments: current ? readEnvironmentRefs(current.environments) : [],
    visibility: readAppVisibility(current),
  }
}

const readAppAccessReview = (value: Record<string, unknown>): AppAccessReview => {
  const current = isRecord(value.current) ? value.current : null
  const requested = isRecord(value.requested) ? value.requested : {}
  return {
    app: readAppRef(requested.app),
    environments: readEnvironmentRefs(requested.environments),
    visibility: readAppVisibility(requested),
    access: requested.access === 'read_write' ? 'read_write' : 'read',
    durationSeconds: seconds(requested.durationSeconds),
    reuses:
      current && typeof current.connectionId === 'string' && typeof current.name === 'string'
        ? { connectionId: current.connectionId, name: current.name }
        : null,
  }
}

const readGrantedWorkflows = (current: unknown): GrantedWorkflows | null =>
  isRecord(current) && Array.isArray(current.workflows)
    ? {
        workflows: current.workflows.flatMap((workflow) =>
          isRecord(workflow) &&
          typeof workflow.name === 'string' &&
          typeof workflow.agentName === 'string'
            ? [{ name: workflow.name, agentName: workflow.agentName }]
            : []
        ),
        hiddenCount:
          typeof current.hiddenWorkflowCount === 'number' ? current.hiddenWorkflowCount : 0,
      }
    : null

const readOverrides = (value: unknown): OverriddenRule[] =>
  Array.isArray(value)
    ? value.flatMap((entry): OverriddenRule[] => {
        if (!isRecord(entry)) return []
        const withheld = entry.name === null
        if (!withheld && (typeof entry.name !== 'string' || !entry.name)) return []
        const rule = isRecord(entry.rule) ? readAllowTarget(entry.rule) : null
        const read: OverriddenRule = {
          name: withheld ? null : (entry.name as string),
          effect: entry.effect === 'ask' ? 'ask' : 'block',
          classes: readAppClasses(entry),
          environments: readEnvironmentRefs(entry.environments),
          hiddenEnvironmentCount: readAppVisibility(entry).hiddenEnvironmentCount,
          rule,
          hosts: readAllowHosts(entry.hosts) ?? [],
        }
        if (withheld) return [read]
        const known =
          (entry.effect === 'block' || entry.effect === 'ask') &&
          (read.classes.length > 0 || read.hosts.length > 0) &&
          (!rule || !!rule.class || !!rule.match)
        return known ? [read] : []
      })
    : []

const readContextReview = (value: Record<string, unknown>): ContextReview => {
  const text = (side: unknown) =>
    isRecord(side) && typeof side.markdown === 'string' ? side.markdown : ''
  return { current: text(value.current), requested: text(value.requested) }
}

/** What a request was asked for and what was granted, once approved. */
export type AccessRecord = {
  requestedSeconds: number | null
  grantedSeconds: number | null
  expiresAt: string | null
}

export const readAccessRecord = (value: unknown): AccessRecord | null =>
  isRecord(value)
    ? {
        requestedSeconds: seconds(value.requestedDurationSeconds),
        grantedSeconds: seconds(value.grantedDurationSeconds),
        expiresAt: typeof value.expiresAt === 'string' ? value.expiresAt : null,
      }
    : null

/** The server's review of a request's action, or null when it gives none. */
export const readActionReview = (value: unknown): ActionReview | null => {
  if (!isRecord(value)) return null
  const type = requestActionType(value)
  if (!type) return null
  return {
    type,
    title: typeof value.title === 'string' ? value.title : '',
    requiresSecret: value.requiresSecret === true,
    current: readSnapshot(value.current),
    requested: readSnapshot(value.requested),
    ...(type === REQUEST_ACTION_TYPES.update
      ? { grantedWorkflows: readGrantedWorkflows(value.current) }
      : {}),
    ...(type === REQUEST_ACTION_TYPES.create ||
    type === REQUEST_ACTION_TYPES.update ||
    type === REQUEST_ACTION_TYPES.appAccess
      ? { overrides: readOverrides(value.overrides) }
      : {}),
    ...(type === REQUEST_ACTION_TYPES.allow ? { allow: readAllowReview(value) } : {}),
    ...(type === REQUEST_ACTION_TYPES.renew ? { renew: readRenewReview(value) } : {}),
    ...(type === REQUEST_ACTION_TYPES.contextUpdate ? { context: readContextReview(value) } : {}),
    ...(type === REQUEST_ACTION_TYPES.appAccess ? { appAccess: readAppAccessReview(value) } : {}),
  }
}

const CLASS_NOUNS: Record<AppClass, string> = {
  read: 'reads',
  create: 'creates',
  update: 'updates',
  delete: 'deletes',
}

const classNouns = (classes: readonly AppClass[]): string => {
  const writes = WRITE_CLASSES.every((name) => classes.includes(name))
  return listWords([
    ...APP_CLASSES.filter(
      (name) => classes.includes(name) && !(writes && WRITE_CLASSES.includes(name))
    ).map((name) => CLASS_NOUNS[name]),
    ...(writes ? ['writes'] : []),
  ])
}

/** "delete calls", "POST calls to /admin/*", and the default as "every call by default". */
const ruleCalls = (rule: AllowTarget | null): string => {
  if (!rule) return 'every call by default'
  if (rule.class) return `${rule.class} calls`
  const methods = rule.match?.methods?.length ? `${listWords(rule.match.methods)} calls` : 'calls'
  return rule.match?.path ? `${methods} to ${rule.match.path}` : methods
}

const withHiddenEnvironments = (names: string[], hidden: number): string =>
  listWords(
    hidden > 0
      ? [
          ...names,
          names.length
            ? `${hidden} more you can't access`
            : `${hidden} environment${hidden === 1 ? '' : 's'} you can't access`,
        ]
      : names
  )

export type AppAccessChoice = {
  access: AppAccessLevel
  environmentIds: string[]
  /** Whether fewer environments are approved than asked for: the Connection reused may differ. */
  narrowed: boolean
}

/** With a `choice`, only the level picked and the environments still ticked count. */
export const overrideLines = (review: ActionReview, choice?: AppAccessChoice): string[] => {
  const lines = new Set<string>()
  const access = choice?.access ?? review.appAccess?.access ?? 'read'
  // What the approved grant does with each class: it allows reads, and writes at Read and write.
  const granted = (name: AppClass) => (name === 'read' || access === 'read_write' ? 'allow' : 'ask')
  const target = (!choice?.narrowed && review.appAccess?.reuses?.name) || 'The new Connection'
  for (const entry of review.overrides ?? []) {
    if (entry.name === null) {
      lines.add("Approving this overrides a restriction on a Connection you can't access.")
      continue
    }
    const lead = `Approving this overrides ${entry.effect === 'block' ? 'a block' : 'an ask'}: ${
      entry.name
    } ${entry.effect === 'block' ? 'blocks' : 'asks before'}`
    if (entry.classes.length) {
      const environments = choice
        ? entry.environments.filter((environment) => choice.environmentIds.includes(environment.id))
        : entry.environments
      // Approving covers only the environments the reviewer can access.
      const hidden = choice ? 0 : entry.hiddenEnvironmentCount
      if (environments.length === 0 && hidden === 0) continue
      const where = withHiddenEnvironments(
        environments.map((environment) => environment.name),
        hidden
      )
      for (const effect of ['allow', 'ask'] as const) {
        const classes = entry.classes.filter(
          (name) => granted(name) === effect && (entry.effect === 'block' || effect === 'allow')
        )
        if (classes.length)
          lines.add(
            `${lead} ${classNouns(classes)} on ${where}. ${target} ${
              effect === 'allow' ? 'allows them' : 'asks before them'
            }.`
          )
      }
    } else {
      const after =
        review.type === REQUEST_ACTION_TYPES.update
          ? `Calls through ${review.current?.name || 'this Connection'} follow only its own access rules.`
          : 'The new Connection has no access rules.'
      lines.add(
        `${lead} ${ruleCalls(entry.rule)} on ${listWords(entry.hosts.map(describeHttpHost))}. ${after}`
      )
    }
  }
  return Array.from(lines)
}

/** What an action as filed or as applied asks for, for a summary. */
export const readActionSnapshot = (action: unknown): ReviewSnapshot | null =>
  isRecord(action) && (action.name !== undefined || action.definition !== undefined)
    ? readSnapshot(action)
    : null

/** The AgentConnections permission approving an action takes, if any. */
export const requestActionPermission = (
  type: RequestActionType
): 'create' | 'update' | 'read' | null => {
  switch (type) {
    case REQUEST_ACTION_TYPES.create:
      return 'create'
    case REQUEST_ACTION_TYPES.contextUpdate:
      return null
    // Ending a grant takes what revoking it directly does.
    case REQUEST_ACTION_TYPES.remove:
    case REQUEST_ACTION_TYPES.allow:
    case REQUEST_ACTION_TYPES.renew:
    // Approval creates a Connection only when none covers exactly these environments.
    case REQUEST_ACTION_TYPES.appAccess:
      return 'read'
    default:
      return 'update'
  }
}

/** Whether approving the action also takes reading integration credentials. Renewing access to a
 * packaged service does: its Connection is built on one. */
export const requestActionReadsCredentials = (
  type: RequestActionType,
  serviceType?: string | null
): boolean =>
  type === REQUEST_ACTION_TYPES.renew &&
  !isAppConnection(serviceType) &&
  !isCustomConnection(serviceType)

/** Whether an approval for this action may be left without an end. A temporary allow always ends. */
export const actionAllowsUntilRevoked = (type: RequestActionType | null | undefined): boolean =>
  type !== REQUEST_ACTION_TYPES.allow

/** Whether the action ends in access that lasts for a time. */
export const actionTakesDuration = (type: RequestActionType | null | undefined): boolean =>
  type === REQUEST_ACTION_TYPES.create ||
  type === REQUEST_ACTION_TYPES.allow ||
  type === REQUEST_ACTION_TYPES.renew ||
  type === REQUEST_ACTION_TYPES.appAccess

/**
 * The allow a reviewer approves after narrowing it. It keeps the Connection
 * and the call the request named; only the rule is the reviewer's.
 */
export const editedAllowAction = (
  original: unknown,
  allow: AllowTarget
): Record<string, unknown> | null => {
  if (requestActionType(original) !== REQUEST_ACTION_TYPES.allow || !isRecord(original)) return null
  return {
    type: REQUEST_ACTION_TYPES.allow,
    version: REQUEST_ACTION_VERSION,
    connectionId: original.connectionId,
    allow,
    ...(original.blockedCall !== undefined && original.blockedCall !== null
      ? { blockedCall: original.blockedCall }
      : {}),
  }
}

/**
 * App access as a reviewer approves it: the same app, the environments left
 * ticked, and the access level chosen.
 */
export const editedAppAccessAction = (
  original: unknown,
  environmentIds: string[],
  access: AppAccessLevel
): Record<string, unknown> | null =>
  requestActionType(original) === REQUEST_ACTION_TYPES.appAccess && isRecord(original)
    ? {
        type: REQUEST_ACTION_TYPES.appAccess,
        version: REQUEST_ACTION_VERSION,
        appId: original.appId,
        environmentIds,
        access,
      }
    : null

/** What an applied app access request gave for writing, once approved. */
export const readWriteAccess = (
  applied: unknown
): { grantedSeconds: number | null; expiresAt: string | null } | null => {
  if (!isRecord(applied) || !isRecord(applied.writeAccess)) return null
  return {
    grantedSeconds: seconds(applied.writeAccess.grantedDurationSeconds),
    expiresAt:
      typeof applied.writeAccess.expiresAt === 'string' ? applied.writeAccess.expiresAt : null,
  }
}

/** The context a reviewer approves after editing the requested text. */
export const editedContextAction = (
  original: unknown,
  markdown: string
): Record<string, unknown> | null =>
  requestActionType(original) === REQUEST_ACTION_TYPES.contextUpdate
    ? { type: REQUEST_ACTION_TYPES.contextUpdate, version: REQUEST_ACTION_VERSION, markdown }
    : null

/**
 * The action a reviewer approves after editing the request. The type and Connection stay as
 * requested; only the name and definition are the reviewer's. A change carries the name only
 * when the request named one or the reviewer changed it from `requestedName`, so a rename made
 * meanwhile stays.
 */
export const editedRequestAction = (
  original: unknown,
  name: string,
  definition: HttpDefinition,
  requestedName?: string
): Record<string, unknown> | null => {
  const type = requestActionType(original)
  if (!type || !isRecord(original)) return null
  if (type === REQUEST_ACTION_TYPES.create)
    return {
      type,
      version: REQUEST_ACTION_VERSION,
      serviceType: 'http',
      name,
      definition,
    }
  if (type === REQUEST_ACTION_TYPES.update)
    return {
      type,
      version: REQUEST_ACTION_VERSION,
      connectionId: original.connectionId,
      ...(typeof original.name === 'string' || name !== requestedName ? { name } : {}),
      definition,
    }
  return null
}

/** How a request was approved, in words. Stored as data so stronger levels can follow. */
export const approvalLabel = (approval: unknown): string => {
  if (!isRecord(approval) || typeof approval.assurance !== 'string') return ''
  if (approval.assurance === 'session') return 'a signed-in Console session'
  return approval.assurance.replace(/_/g, ' ')
}

// --- Narrowing an allow ---------------------------------------------------

export type AllowDraft = {
  scope: 'class' | 'match'
  class: OperationClass | ''
  methods: string[]
  path: string
}

const seedMethods = (method: string | undefined): string[] => {
  const upper = (method ?? '').trim().toUpperCase()
  return (HTTP_METHODS as readonly string[]).includes(upper) ? [upper] : []
}

/**
 * The reviewer's starting point: the rule the request asked for. A request
 * for a whole class can be narrowed to the one call that was refused.
 */
export const allowDraftFromTarget = (
  target: AllowTarget,
  blocked: BlockedCall | null
): AllowDraft => {
  if (target.class)
    return {
      scope: 'class',
      class: target.class,
      // Free text from the Agent: only a method the toggles show can be seeded.
      methods: seedMethods(blocked?.method),
      path: blocked?.path ?? '',
    }
  return {
    scope: 'match',
    class: (blocked?.class && (OPERATION_CLASSES as readonly string[]).includes(blocked.class)
      ? blocked.class
      : '') as OperationClass | '',
    methods: [...(target.match?.methods ?? [])],
    path: target.match?.path ?? '',
  }
}

/** The rule an allow draft stands for, or null while it is incomplete. */
export const allowFromDraft = (draft: AllowDraft): AllowTarget | null => {
  if (draft.scope === 'class') return draft.class ? { class: draft.class } : null
  const match: PolicyMatch = {}
  if (draft.methods.length > 0) match.methods = draft.methods
  const path = draft.path.trim()
  if (path) match.path = path
  return match.methods || match.path ? { match } : null
}

export const allowDraftProblem = (draft: AllowDraft): string => {
  if (draft.scope === 'class') return draft.class ? '' : 'Choose a class of calls.'
  const path = draft.path.trim()
  if (draft.methods.length === 0 && !path) return 'Choose a method or enter a path.'
  const problem = path ? pathProblem(path) : ''
  return problem && problem.charAt(0).toUpperCase() + problem.slice(1)
}

/** Whether the reviewer's rule differs from the requested one. */
export const allowEdited = (original: AllowTarget, edited: AllowTarget | null): boolean => {
  const normal = (target: AllowTarget | null) =>
    JSON.stringify(
      target?.class
        ? { class: target.class }
        : target?.match
          ? { methods: [...(target.match.methods ?? [])].sort(), path: target.match.path ?? '' }
          : null
    )
  return normal(original) !== normal(edited)
}
