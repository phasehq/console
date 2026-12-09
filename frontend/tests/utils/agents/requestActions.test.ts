import {
  REQUEST_ACTION_TYPES,
  actionAllowsUntilRevoked,
  actionTakesDuration,
  allowDraftFromTarget,
  allowDraftProblem,
  allowEdited,
  allowFromDraft,
  approvalLabel,
  editedAllowAction,
  editedContextAction,
  editedRequestAction,
  overrideLines,
  readAccessRecord,
  readActionReview,
  readActionSnapshot,
  readAllowTarget,
  readBlockedCall,
  requestActionPermission,
  requestActionReadsCredentials,
  requestActionType,
} from '@/utils/agents/requestActions'
import type { HttpDefinition } from '@/utils/agents/httpDefinition'

const definition: HttpDefinition = {
  specVersion: 1,
  hosts: [{ match: 'exact', value: 'api.example.com' }],
  fields: [{ name: 'token', kind: 'secret', source: { type: 'sealed' } }],
  injections: [{ type: 'header', name: 'Authorization', prefix: 'Bearer ', field: 'token' }],
}

describe('request actions', () => {
  test('knows the four action types and nothing else', () => {
    expect(requestActionType({ type: 'agent_connection.create' })).toBe('agent_connection.create')
    expect(requestActionType({ type: 'agent_connection.remove' })).toBe('agent_connection.remove')
    expect(requestActionType({ type: 'something.else' })).toBeNull()
    expect(requestActionType(null)).toBeNull()
    expect(requestActionType('agent_connection.create')).toBeNull()
  })

  test('reads the server review, tolerating missing sides', () => {
    expect(
      readActionReview({
        type: 'agent_connection.update',
        title: 'Change hosts on Example',
        requiresSecret: true,
        current: { name: 'Example', definition },
        requested: { name: 'Example', definition: { not: 'a definition' } },
      })
    ).toEqual({
      type: 'agent_connection.update',
      title: 'Change hosts on Example',
      requiresSecret: true,
      current: { name: 'Example', definition },
      // It carried a definition, but one that cannot be read.
      requested: { name: 'Example', definition: null, definitionUnreadable: true },
      grantedWorkflows: null,
      overrides: [],
    })
    expect(
      readActionReview({ type: 'agent_connection.remove', title: 'Remove', current: null })
    ).toMatchObject({ requiresSecret: false, current: null, requested: null })
    expect(readActionReview(null)).toBeNull()
    expect(readActionReview({ type: 'unknown' })).toBeNull()
  })

  test('reads what an action asks for, when it asks for anything', () => {
    expect(
      readActionSnapshot({ type: 'agent_connection.create', name: 'Example', definition })
    ).toEqual({ name: 'Example', definition })
    expect(readActionSnapshot({ type: 'agent_connection.remove', connectionId: 'c' })).toBeNull()
  })

  test('maps each action to the Connection permission it takes', () => {
    expect(requestActionPermission('agent_connection.create')).toBe('create')
    expect(requestActionPermission('agent_connection.update')).toBe('update')
    expect(requestActionPermission('agent_connection.secret_update')).toBe('update')
    expect(requestActionPermission('agent_connection.remove')).toBe('read')
  })

  test('only renewing access to a packaged service also reads integration credentials', () => {
    expect(requestActionReadsCredentials('agent_grant.renew', 'aws')).toBe(true)
    expect(requestActionReadsCredentials('agent_grant.renew', 'github')).toBe(true)
    expect(requestActionReadsCredentials('agent_grant.renew', 'http')).toBe(false)
    expect(requestActionReadsCredentials('agent_grant.renew', 'phase_app')).toBe(false)
    expect(requestActionReadsCredentials('agent_grant.allow', 'aws')).toBe(false)
    expect(requestActionReadsCredentials('agent_connection.remove', 'aws')).toBe(false)
  })

  test('an edited action keeps the type and target of the request', () => {
    expect(
      editedRequestAction(
        { type: 'agent_connection.create', version: 1, serviceType: 'http', name: 'Old' },
        'New',
        definition
      )
    ).toEqual({
      type: 'agent_connection.create',
      version: 1,
      serviceType: 'http',
      name: 'New',
      definition,
    })
    expect(
      editedRequestAction(
        { type: 'agent_connection.update', version: 1, connectionId: 'connection-1' },
        'New',
        definition,
        'Old'
      )
    ).toEqual({
      type: 'agent_connection.update',
      version: 1,
      connectionId: 'connection-1',
      name: 'New',
      definition,
    })
    // Nothing to edit on these.
    expect(
      editedRequestAction({ type: 'agent_connection.secret_update' }, 'New', definition)
    ).toBeNull()
    expect(editedRequestAction({ type: 'agent_connection.remove' }, 'New', definition)).toBeNull()
  })

  test('an edited change names the Connection only when the request did or the reviewer renamed it', () => {
    const update = { type: 'agent_connection.update', version: 1, connectionId: 'connection-1' }

    expect(editedRequestAction(update, 'Example', definition, 'Example')).toEqual({
      type: 'agent_connection.update',
      version: 1,
      connectionId: 'connection-1',
      definition,
    })
    expect(editedRequestAction(update, 'Renamed', definition, 'Example')).toMatchObject({
      name: 'Renamed',
    })
    expect(
      editedRequestAction({ ...update, name: 'Example' }, 'Example', definition, 'Example')
    ).toMatchObject({ name: 'Example' })
  })

  test('says how a request was approved', () => {
    expect(approvalLabel({ version: 1, assurance: 'session' })).toBe('a signed-in Console session')
    expect(approvalLabel({ version: 2, assurance: 'hardware_touch' })).toBe('hardware touch')
    expect(approvalLabel(null)).toBe('')
  })
})

describe('requests for access, renewals and context', () => {
  const blockedCall = {
    method: 'DELETE',
    host: 'api.github.com',
    path: '/repos/acme/x',
    class: 'delete',
  }

  test('knows the three new action types', () => {
    expect(requestActionType({ type: 'agent_grant.allow' })).toBe('agent_grant.allow')
    expect(requestActionType({ type: 'agent_grant.renew' })).toBe('agent_grant.renew')
    expect(requestActionType({ type: 'agent_workflow.context_update' })).toBe(
      'agent_workflow.context_update'
    )
  })

  test('reads an allow review: the blocked call, the rule, the duration and the grant as it is', () => {
    const review = readActionReview({
      type: 'agent_grant.allow',
      title: 'Allow DELETE /repos/acme/x on GitHub',
      requiresSecret: false,
      current: {
        name: 'GitHub',
        policy: { version: 1, default: 'allow', rules: [{ class: 'delete', effect: 'ask' }] },
        temporaryAllows: [{ id: 'a', class: 'read', expiresAt: '2999-01-01T00:00:00Z' }],
      },
      requested: {
        allow: { match: { methods: ['DELETE'], path: '/repos/acme/x' } },
        blockedCall,
        durationSeconds: 3600,
      },
    })
    expect(review?.allow).toMatchObject({
      connectionName: 'GitHub',
      allow: { match: { methods: ['DELETE'], path: '/repos/acme/x' } },
      blockedCall,
      durationSeconds: 3600,
    })
    expect(review?.allow?.policy?.rules).toEqual([{ class: 'delete', effect: 'ask' }])
    expect(review?.allow?.temporaryAllows).toHaveLength(1)
  })

  test('reads a renew review, and a state it does not know as no grant', () => {
    expect(
      readActionReview({
        type: 'agent_grant.renew',
        title: 'Renew access to GitHub',
        current: { name: 'GitHub', state: 'expired', expiresAt: '2026-11-13T00:00:00Z' },
        requested: { durationSeconds: 86400 },
      })?.renew
    ).toEqual({
      connectionName: 'GitHub',
      state: 'expired',
      expiresAt: '2026-11-13T00:00:00Z',
      revokedAt: null,
      policy: null,
      durationSeconds: 86400,
      app: null,
      environments: [],
      visibility: { appRestricted: false, hiddenEnvironmentCount: 0 },
    })
    // A grant a member ended before its expiry carries when that was.
    expect(
      readActionReview({
        type: 'agent_grant.renew',
        current: {
          name: 'GitHub',
          state: 'revoked',
          expiresAt: '2026-11-13T00:00:00Z',
          revokedAt: '2026-11-12T20:00:00Z',
        },
        requested: {},
      })?.renew
    ).toMatchObject({ state: 'revoked', revokedAt: '2026-11-12T20:00:00Z' })
    // On an app Connection the review carries what the renewed access reaches.
    const app = readActionReview({
      type: 'agent_grant.renew',
      title: 'Renew access to Orders secrets',
      current: {
        name: 'Orders secrets',
        state: 'expired',
        app: { id: 'app-1', name: 'Orders' },
        environments: [{ id: 'env-1', name: 'Production', envType: 'PROD' }],
        hiddenEnvironmentCount: 1,
      },
      requested: {},
    })?.renew
    expect(app?.app).toEqual({ id: 'app-1', name: 'Orders' })
    expect(app?.environments.map((environment) => environment.name)).toEqual(['Production'])
    expect(app?.visibility).toEqual({ appRestricted: false, hiddenEnvironmentCount: 1 })
    // The rules the renewed access runs under, when the Connection takes them.
    expect(
      readActionReview({
        type: 'agent_grant.renew',
        current: {
          name: 'Orders secrets',
          state: 'expired',
          policy: { version: 1, default: 'allow', rules: [{ class: 'delete', effect: 'ask' }] },
        },
        requested: {},
      })?.renew?.policy?.rules
    ).toEqual([{ class: 'delete', effect: 'ask' }])
    expect(
      readActionReview({ type: 'agent_grant.renew', current: { state: 'weird' }, requested: {} })
        ?.renew?.state
    ).toBe('none')
  })

  test('reads a context review as plain text on both sides', () => {
    expect(
      readActionReview({
        type: 'agent_workflow.context_update',
        title: 'Update the context of Default',
        current: { markdown: 'old' },
        requested: { markdown: '<script>x</script>' },
      })?.context
    ).toEqual({ current: 'old', requested: '<script>x</script>' })
  })

  test('a new Connection carries the duration it asks for', () => {
    expect(
      readActionReview({
        type: 'agent_connection.create',
        current: null,
        requested: { name: 'Example', definition, durationSeconds: 7200 },
      })?.requested?.durationSeconds
    ).toBe(7200)
  })

  test('says which approvals need which permission and which may last until revoked', () => {
    expect(requestActionPermission(REQUEST_ACTION_TYPES.allow)).toBe('read')
    expect(requestActionPermission(REQUEST_ACTION_TYPES.renew)).toBe('read')
    expect(requestActionPermission(REQUEST_ACTION_TYPES.contextUpdate)).toBeNull()
    expect(actionAllowsUntilRevoked(REQUEST_ACTION_TYPES.allow)).toBe(false)
    expect(actionAllowsUntilRevoked(REQUEST_ACTION_TYPES.renew)).toBe(true)
    expect(actionAllowsUntilRevoked(REQUEST_ACTION_TYPES.create)).toBe(true)
    expect(actionTakesDuration(REQUEST_ACTION_TYPES.create)).toBe(true)
    expect(actionTakesDuration(REQUEST_ACTION_TYPES.remove)).toBe(false)
    expect(actionTakesDuration(REQUEST_ACTION_TYPES.contextUpdate)).toBe(false)
  })

  test('narrows an allow to a class or to a method and path, and refuses an empty rule', () => {
    const asked = { match: { methods: ['DELETE'], path: '/repos/acme/x' } }
    const draft = allowDraftFromTarget(asked, readBlockedCall(blockedCall))
    expect(allowFromDraft(draft)).toEqual(asked)
    expect(allowEdited(asked, allowFromDraft(draft))).toBe(false)
    expect(allowEdited(asked, allowFromDraft({ ...draft, path: '/repos/acme/x/*' }))).toBe(true)
    // A class request can be narrowed to the one call that was refused.
    const classDraft = allowDraftFromTarget({ class: 'delete' }, readBlockedCall(blockedCall))
    expect(allowFromDraft(classDraft)).toEqual({ class: 'delete' })
    expect(allowFromDraft({ ...classDraft, scope: 'match' })).toEqual({
      match: { methods: ['DELETE'], path: '/repos/acme/x' },
    })
    expect(allowDraftProblem({ ...draft, methods: [], path: '' })).toMatch(/Choose a method/)
    expect(allowDraftProblem({ ...draft, path: 'x' })).toMatch(/begins with/)
    expect(allowDraftProblem({ ...draft, path: '/repos/a%2Fb' })).toMatch(/^Write the path decoded/)
    expect(allowDraftProblem({ ...draft, path: '/repos/a\nb' })).toBe(
      'The path has a control character.'
    )
    expect(allowDraftProblem({ ...classDraft, class: '' })).toMatch(/Choose a class/)
  })

  test('a blocked call with a method the toggles do not show seeds no method', () => {
    const odd = readBlockedCall({ ...blockedCall, method: 'PURGE' })
    const draft = allowDraftFromTarget({ class: 'delete' }, odd)
    expect(draft.methods).toEqual([])
    const narrowed = { ...draft, scope: 'match' as const }
    expect(allowFromDraft(narrowed)).toEqual({ match: { path: '/repos/acme/x' } })
    expect(allowDraftProblem({ ...narrowed, path: '' })).toMatch(/Choose a method/)
    expect(allowDraftFromTarget({ class: 'delete' }, readBlockedCall(blockedCall)).methods).toEqual(
      ['DELETE']
    )
  })

  test('an allow names a class or a method and path, never an AWS action', () => {
    expect(readAllowTarget({ class: 'delete' })).toEqual({ class: 'delete' })
    expect(readAllowTarget({ match: { methods: ['DELETE'], path: '/repos/acme/x' } })).toEqual({
      match: { methods: ['DELETE'], path: '/repos/acme/x' },
    })
    expect(readAllowTarget({ class: 'admin' })).toEqual({})
    expect(readAllowTarget({ operation: 'ec2:TerminateInstances' })).toEqual({})
    expect(readBlockedCall({ ...blockedCall, operation: 'ec2:TerminateInstances' })).toEqual(
      blockedCall
    )
  })

  test('the edited allow keeps the Connection and the refused call and never a credential-minting class', () => {
    const original = {
      type: 'agent_grant.allow',
      version: 1,
      connectionId: 'c1',
      allow: { class: 'delete' },
      blockedCall,
    }
    const edited = editedAllowAction(original, {
      match: { methods: ['DELETE'], path: '/repos/acme/x' },
    })
    expect(edited).toEqual({
      type: 'agent_grant.allow',
      version: 1,
      connectionId: 'c1',
      allow: { match: { methods: ['DELETE'], path: '/repos/acme/x' } },
      blockedCall,
    })
    expect(JSON.stringify(edited)).not.toContain('credential_minting')
    expect(editedAllowAction({ type: 'agent_connection.create' }, { class: 'read' })).toBeNull()
  })

  test('the edited context is only the new text', () => {
    expect(
      editedContextAction({ type: 'agent_workflow.context_update', version: 1, markdown: 'a' }, 'b')
    ).toEqual({ type: 'agent_workflow.context_update', version: 1, markdown: 'b' })
    expect(editedContextAction({ type: 'agent_grant.allow' }, 'b')).toBeNull()
  })

  test('reads what was asked and what was granted', () => {
    expect(
      readAccessRecord({
        requestedDurationSeconds: 3600,
        grantedDurationSeconds: 86400,
        expiresAt: '2026-11-15T10:00:00Z',
      })
    ).toEqual({ requestedSeconds: 3600, grantedSeconds: 86400, expiresAt: '2026-11-15T10:00:00Z' })
    expect(
      readAccessRecord({
        requestedDurationSeconds: 3600,
        grantedDurationSeconds: null,
        expiresAt: null,
      })
    ).toEqual({ requestedSeconds: 3600, grantedSeconds: null, expiresAt: null })
    expect(readAccessRecord(null)).toBeNull()
  })
})

describe("rules on the Workflow's other Connections that approving overrides", () => {
  const billing = {
    connectionId: 'c-2',
    name: 'Billing API (read-only)',
    effect: 'block',
    rule: { class: 'delete' },
    hosts: [{ match: 'exact', value: 'api.example.com' }],
  }
  const satcom = {
    connectionId: 'c-3',
    name: 'Satcom production',
    effect: 'block',
    classes: ['create', 'update', 'delete'],
    environments: [{ id: 'env-prd', name: 'Production', envType: 'prod' }],
    hiddenEnvironmentCount: 0,
  }
  const create = (overrides: unknown) =>
    readActionReview({
      type: 'agent_connection.create',
      title: 'Add Connection: Example API',
      current: null,
      requested: { name: 'Example API', definition },
      overrides,
    })!
  const appAccess = (overrides: unknown, access = 'read_write', reuses: unknown = null) =>
    readActionReview({
      type: 'agent_connection.app_access',
      title: 'Read and write secrets in orders (Production)',
      current: reuses,
      requested: {
        app: { id: 'app-1', name: 'orders' },
        environments: [{ id: 'env-prd', name: 'Production', envType: 'prod' }],
        access,
      },
      overrides,
    })!

  test('reads each rule, and drops what it cannot read', () => {
    expect(
      create([
        billing,
        satcom,
        { connectionId: null, name: null },
        'not an entry',
        { ...billing, effect: 'allow' },
        { ...billing, name: '' },
        { ...billing, rule: { operation: 'ec2:TerminateInstances' } },
        { ...billing, hosts: [{ match: 'glob', value: '*' }] },
        { ...satcom, classes: ['admin'] },
      ]).overrides
    ).toEqual([
      {
        name: 'Billing API (read-only)',
        effect: 'block',
        classes: [],
        environments: [],
        hiddenEnvironmentCount: 0,
        rule: { class: 'delete' },
        hosts: [{ match: 'exact', value: 'api.example.com' }],
      },
      {
        name: 'Satcom production',
        effect: 'block',
        classes: ['create', 'update', 'delete'],
        environments: [{ id: 'env-prd', name: 'Production', envType: 'prod' }],
        hiddenEnvironmentCount: 0,
        rule: null,
        hosts: [],
      },
      {
        name: null,
        effect: 'block',
        classes: [],
        environments: [],
        hiddenEnvironmentCount: 0,
        rule: null,
        hosts: [],
      },
    ])
    expect(create(undefined).overrides).toEqual([])
    expect(create('nothing').overrides).toEqual([])
    expect(
      readActionReview({ type: 'agent_connection.remove', current: null, overrides: [billing] })
    ).not.toHaveProperty('overrides')
  })

  test('says what a new Connection gets around, and nothing when there is nothing', () => {
    expect(overrideLines(create([billing]))).toEqual([
      'Approving this overrides a block: Billing API (read-only) blocks delete calls on api.example.com. The new Connection has no access rules.',
    ])
    expect(
      overrideLines(
        create([
          {
            ...billing,
            effect: 'ask',
            rule: { match: { methods: ['POST', 'PUT'], path: '/admin/*' } },
            hosts: [{ match: 'suffix', value: '.example.com' }],
          },
          { ...billing, rule: null },
        ])
      )
    ).toEqual([
      'Approving this overrides an ask: Billing API (read-only) asks before POST and PUT calls to /admin/* on *.example.com. The new Connection has no access rules.',
      'Approving this overrides a block: Billing API (read-only) blocks every call by default on api.example.com. The new Connection has no access rules.',
    ])
    expect(overrideLines(create([]))).toEqual([])
  })

  test('an update says its own rules are all that apply to calls through it', () => {
    const review = readActionReview({
      type: 'agent_connection.update',
      current: { name: 'Example API', definition },
      requested: { name: 'Example API', definition },
      overrides: [billing],
    })!
    expect(overrideLines(review)).toEqual([
      'Approving this overrides a block: Billing API (read-only) blocks delete calls on api.example.com. Calls through Example API follow only its own access rules.',
    ])
  })

  test('a Connection the viewer may not see is mentioned once, and not named', () => {
    expect(
      overrideLines(
        create([
          { connectionId: null, name: null },
          { connectionId: null, name: null },
        ])
      )
    ).toEqual(["Approving this overrides a restriction on a Connection you can't access."])
  })

  test('app access is set against the level, and only an Ask that the level allows counts', () => {
    expect(overrideLines(appAccess([satcom]))).toEqual([
      'Approving this overrides a block: Satcom production blocks writes on Production. The new Connection allows them.',
    ])
    expect(overrideLines(appAccess([satcom], 'read'))).toEqual([
      'Approving this overrides a block: Satcom production blocks writes on Production. The new Connection asks before them.',
    ])
    const asking = { ...satcom, effect: 'ask' }
    expect(overrideLines(appAccess([asking], 'read'))).toEqual([])
    expect(overrideLines(appAccess([asking]))).toEqual([
      'Approving this overrides an ask: Satcom production asks before writes on Production. The new Connection allows them.',
    ])
    const everything = { ...satcom, classes: ['read', 'create', 'update', 'delete'] }
    expect(overrideLines(appAccess([everything], 'read'))).toEqual([
      'Approving this overrides a block: Satcom production blocks reads on Production. The new Connection allows them.',
      'Approving this overrides a block: Satcom production blocks writes on Production. The new Connection asks before them.',
    ])
    expect(overrideLines(appAccess([{ ...satcom, classes: ['create', 'delete'] }]))).toEqual([
      'Approving this overrides a block: Satcom production blocks creates and deletes on Production. The new Connection allows them.',
    ])
  })

  test('app access names the Connection it reuses, and counts environments the viewer cannot see', () => {
    const hidden = {
      ...satcom,
      environments: [{ id: 'env-dev', name: 'Development', envType: 'dev' }],
      hiddenEnvironmentCount: 2,
    }
    const reuses = { connectionId: 'c-1', name: 'orders secrets', policy: {} }
    expect(overrideLines(appAccess([hidden], 'read_write', reuses))).toEqual([
      "Approving this overrides a block: Satcom production blocks writes on Development and 2 more you can't access. orders secrets allows them.",
    ])
    expect(
      overrideLines(appAccess([{ ...hidden, environments: [], hiddenEnvironmentCount: 1 }]))
    ).toEqual([
      "Approving this overrides a block: Satcom production blocks writes on 1 environment you can't access. The new Connection allows them.",
    ])
  })

  test("the reviewer's choice decides the level and which environments count", () => {
    const review = appAccess([satcom], 'read', {
      connectionId: 'c-1',
      name: 'orders secrets',
      policy: {},
    })
    expect(
      overrideLines(review, { access: 'read_write', environmentIds: ['env-prd'], narrowed: false })
    ).toEqual([
      'Approving this overrides a block: Satcom production blocks writes on Production. orders secrets allows them.',
    ])
    expect(
      overrideLines(review, { access: 'read_write', environmentIds: ['env-prd'], narrowed: true })
    ).toEqual([
      'Approving this overrides a block: Satcom production blocks writes on Production. The new Connection allows them.',
    ])
    expect(
      overrideLines(review, { access: 'read_write', environmentIds: ['env-dev'], narrowed: true })
    ).toEqual([])
    // Approving covers only the environments the reviewer can see.
    expect(
      overrideLines(appAccess([{ ...satcom, environments: [], hiddenEnvironmentCount: 1 }]), {
        access: 'read_write',
        environmentIds: ['env-prd'],
        narrowed: false,
      })
    ).toEqual([])
  })
})
