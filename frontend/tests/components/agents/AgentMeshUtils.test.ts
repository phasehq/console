import {
  buildMeshModel,
  chipMeshModel,
  filterMeshModel,
  meshEdgeMiddle,
  meshEdgePath,
  meshFilterOptions,
  meshFocusKeys,
  meshNodeKey,
  meshPendingRequestCount,
  pendingMeshModel,
  meshRelativeAge,
  meshRequestTargetLabel,
} from '@/components/agents/AgentMeshUtils'

const deployBot = {
  id: 'agent-1',
  name: 'Deploy bot',
  harnessType: 'CODEX',
  status: 'ACTIVE',
  canMintToken: true,
}

const workflowInput = (
  id: string,
  name: string,
  agentId: string,
  createdAt: string | null = null,
  connectionIds: string[] = []
) => ({
  id,
  name,
  agentId,
  createdAt,
  grants: connectionIds.map((connectionId) => ({
    connection: { id: connectionId, name: connectionId, serviceType: 'aws' },
  })),
})

const model = buildMeshModel({
  agents: [
    {
      id: 'agent-1',
      name: 'Deploy bot',
      harnessType: 'CODEX',
      status: 'ACTIVE',
      canMintToken: true,
    },
  ],
  workflows: [
    {
      id: 'workflow-1',
      name: 'Deploy',
      agentId: 'agent-1',
      grants: [
        {
          id: 'grant-1',
          connection: {
            id: 'connection-1',
            name: 'AWS production',
            serviceType: 'aws',
            state: 'active',
            authentication: {
              id: 'credential-1',
              name: 'EC2 deployer',
              provider: { id: 'aws', name: 'AWS' },
            },
          },
        },
      ],
    },
  ],
  requests: [
    {
      id: 'request-1',
      kind: 'credential_update',
      status: 'pending',
      credentialProvider: 'aws_assume_role',
      credentialName: 'EC2 deployer',
      createdAt: '2026-09-07T00:00:00Z',
      agent: { id: 'agent-1', name: 'Deploy bot' },
      workflow: { id: 'workflow-1', name: 'Deploy' },
    },
  ],
})

describe('Agent mesh model', () => {
  test('builds one credential-backed grant edge and a pending request chip', () => {
    expect(model.edges).toEqual([
      expect.objectContaining({
        fromKey: 'workflow:workflow-1',
        toKey: 'connection:connection-1',
        kind: 'grant',
      }),
    ])
    expect(model.connections[0]).toEqual(
      expect.objectContaining({
        name: 'AWS production',
        state: 'active',
        authentication: expect.objectContaining({ name: 'EC2 deployer' }),
        workflowCount: 1,
      })
    )
    expect(model.agents[0].pendingRequests[0]).toEqual(
      expect.objectContaining({ kind: 'CREDENTIAL_UPDATE', targetLabel: 'EC2 deployer' })
    )
  })

  test('filters by integration credentials without inventing additional nodes', () => {
    const filtered = filterMeshModel(
      {
        ...model,
        agents: model.agents.map((agent) => ({ ...agent, pendingRequests: [] })),
      },
      'ec2 deployer'
    )
    expect(filtered.agents).toHaveLength(0)
    expect(filtered.connections.map(({ id }) => id)).toEqual(['connection-1'])
    expect(filtered.edges).toHaveLength(0)
  })

  test("puts the Agent's first Workflow first, then the rest A–Z", () => {
    const ordered = buildMeshModel({
      agents: [deployBot],
      workflows: [
        workflowInput('billing', 'Billing', 'agent-1', '2026-09-02T00:00:00Z'),
        workflowInput('default', 'Default', 'agent-1', '2026-09-01T00:00:00Z'),
        workflowInput('audits', 'audits', 'agent-1', '2026-09-03T00:00:00Z'),
      ],
    })

    expect(ordered.agents[0].workflows.map(({ name }) => name)).toEqual([
      'Default',
      'audits',
      'Billing',
    ])
  })

  test('lists the pending request closest to expiring first', () => {
    const request = (id: string, createdAt: string, expiresAt: string | null) => ({
      id,
      kind: 'setup',
      status: 'pending',
      createdAt,
      expiresAt,
      agent: { id: 'agent-1' },
      workflow: { id: 'workflow-1', name: 'Deploy' },
    })
    const withRequests = buildMeshModel({
      agents: [deployBot],
      workflows: [],
      requests: [
        request('later', '2026-09-07T05:00:00Z', '2026-09-10T00:00:00Z'),
        request('no-deadline', '2026-09-07T06:00:00Z', null),
        request('sooner', '2026-09-07T01:00:00Z', '2026-09-07T08:00:00Z'),
      ],
    })

    expect(withRequests.agents[0].pendingRequests.map(({ id }) => id)).toEqual([
      'sooner',
      'later',
      'no-deadline',
    ])
  })
})

describe('Agent mesh focus', () => {
  // Deploy bot and Audit bot share the AWS Connection; only Deploy bot uses the database.
  const shared = buildMeshModel({
    agents: [deployBot, { ...deployBot, id: 'agent-2', name: 'Audit bot' }],
    workflows: [
      workflowInput('deploy', 'Deploy', 'agent-1', null, ['aws']),
      workflowInput('reports', 'Reports', 'agent-1', null, ['database']),
      workflowInput('audit', 'Audit', 'agent-2', null, ['aws']),
    ],
  })
  const focus = (key: string) => [...meshFocusKeys(shared, key)].sort()

  test('an Agent lights its Workflows and their Connections, not Agents sharing them', () => {
    expect(focus(meshNodeKey.agent('agent-1'))).toEqual([
      'agent:agent-1',
      'connection:aws',
      'connection:database',
      'workflow:deploy',
      'workflow:reports',
    ])
  })

  test('a Workflow lights its Agent and Connections, not sibling Workflows', () => {
    expect(focus(meshNodeKey.workflow('deploy'))).toEqual([
      'agent:agent-1',
      'connection:aws',
      'workflow:deploy',
    ])
  })

  test('a Connection lights the Workflows granted it and their Agents', () => {
    expect(focus(meshNodeKey.connection('aws'))).toEqual([
      'agent:agent-1',
      'agent:agent-2',
      'connection:aws',
      'workflow:audit',
      'workflow:deploy',
    ])
  })
})

describe('Agent mesh request focus', () => {
  const request = (id: string, kind: string, workflowId: string, connectionId: string) => ({
    id,
    kind,
    status: 'pending',
    createdAt: '2026-09-07T00:00:00Z',
    agent: { id: 'agent-1' },
    workflow: { id: workflowId, name: workflowId },
    connection: { id: connectionId, name: connectionId },
  })
  // Deploy updates aws credentials, Reports asks for billing, and Audit bot also uses aws.
  const withRequests = buildMeshModel({
    agents: [deployBot, { ...deployBot, id: 'agent-2', name: 'Audit bot' }],
    workflows: [
      workflowInput('deploy', 'Deploy', 'agent-1', null, ['aws']),
      workflowInput('reports', 'Reports', 'agent-1'),
      workflowInput('audit', 'Audit', 'agent-2', null, ['aws']),
    ],
    connections: [{ id: 'billing', name: 'billing', serviceType: 'aws' }],
    requests: [
      request('update', 'credential_update', 'deploy', 'aws'),
      request('setup', 'setup', 'reports', 'billing'),
    ],
  })
  const focus = (key: string) => [...meshFocusKeys(withRequests, key)].sort()

  test('keeps the Workflow and Connection each request names', () => {
    expect(
      withRequests.agents
        .find(({ id }) => id === 'agent-1')!
        .pendingRequests.map(({ id, workflowId, connectionId }) => [id, workflowId, connectionId])
    ).toEqual(
      expect.arrayContaining([
        ['update', 'deploy', 'aws'],
        ['setup', 'reports', 'billing'],
      ])
    )
  })

  test('a credential update lights every Workflow using its Connection', () => {
    expect(focus(meshNodeKey.request('update'))).toEqual([
      'agent:agent-1',
      'agent:agent-2',
      'connection:aws',
      'request:update',
      'workflow:audit',
      'workflow:deploy',
    ])
  })

  test('a setup request lights only its Workflow and the Connection it asks for', () => {
    expect(focus(meshNodeKey.request('setup'))).toEqual([
      'agent:agent-1',
      'connection:billing',
      'request:setup',
      'workflow:reports',
    ])
  })

  test('an Agent includes all its requests, and a Workflow only its own', () => {
    expect(focus(meshNodeKey.agent('agent-1'))).toEqual(
      expect.arrayContaining(['request:update', 'request:setup', 'connection:billing'])
    )
    const workflow = focus(meshNodeKey.workflow('reports'))
    expect(workflow).toEqual(expect.arrayContaining(['request:setup', 'connection:billing']))
    expect(workflow).not.toContain('request:update')
  })

  test('a Connection includes the requests that name it', () => {
    expect(focus(meshNodeKey.connection('billing'))).toEqual([
      'agent:agent-1',
      'connection:billing',
      'request:setup',
      'workflow:reports',
    ])
  })

  test('the pending filter keeps Connections that requests name', () => {
    expect(
      pendingMeshModel(withRequests)
        .connections.map(({ id }) => id)
        .sort()
    ).toEqual(['aws', 'billing'])
  })
})

describe('Agent mesh pending filter', () => {
  const pendingRequest = (id: string, agentId: string) => ({
    id,
    kind: 'setup',
    status: 'pending',
    createdAt: '2026-09-07T00:00:00Z',
    agent: { id: agentId },
    workflow: { id: 'deploy', name: 'Deploy' },
  })
  const withRequests = buildMeshModel({
    agents: [deployBot, { ...deployBot, id: 'agent-2', name: 'Audit bot' }],
    workflows: [
      workflowInput('deploy', 'Deploy', 'agent-1', null, ['aws']),
      workflowInput('reports', 'Reports', 'agent-1', null, ['database']),
      workflowInput('audit', 'Audit', 'agent-2', null, ['aws', 'warehouse']),
    ],
    connections: [
      { id: 'idle', name: 'idle', serviceType: 'aws' },
      { id: 'warehouse', name: 'warehouse', serviceType: 'aws' },
    ],
    requests: [pendingRequest('request-1', 'agent-1'), pendingRequest('request-2', 'agent-1')],
  })

  test('counts pending requests across Agents', () => {
    expect(meshPendingRequestCount(withRequests)).toBe(2)
  })

  test('keeps only Agents with pending requests and the Connections they use', () => {
    const pending = pendingMeshModel(withRequests)

    expect(pending.agents.map(({ id }) => id)).toEqual(['agent-1'])
    expect(pending.connections.map(({ id }) => id).sort()).toEqual(['aws', 'database'])
    expect(pending.edges.map(({ fromKey }) => fromKey).sort()).toEqual([
      'workflow:deploy',
      'workflow:reports',
    ])
  })
})

describe('Agent mesh chip filters', () => {
  const agent = (id: string, harnessType: string) => ({ ...deployBot, id, name: id, harnessType })
  const grant = (id: string, serviceType: string) => ({
    connection: { id, name: id, serviceType },
  })
  const chipModel = buildMeshModel({
    agents: [agent('claude', 'CLAUDE_CODE'), agent('codex', 'CODEX'), agent('idle', 'CODEX')],
    workflows: [
      { id: 'w-claude', name: 'Default', agentId: 'claude', grants: [grant('aws', 'aws')] },
      { id: 'w-codex', name: 'Default', agentId: 'codex', grants: [grant('orders', 'postgres')] },
      { id: 'w-idle', name: 'Default', agentId: 'idle', grants: [] },
    ],
    connections: [{ id: 'billing', name: 'billing', serviceType: 'aws' }],
    requests: [
      {
        id: 'ask',
        kind: 'setup',
        status: 'pending',
        createdAt: '2026-09-07T00:00:00Z',
        agent: { id: 'claude' },
        workflow: { id: 'w-claude', name: 'Default' },
        connection: { id: 'billing', name: 'billing' },
      },
    ],
  })
  const ids = (items: Array<{ id: string }>) => items.map(({ id }) => id).sort()

  test('offers a chip per value in use, and none while all cards share one', () => {
    expect(meshFilterOptions(['CODEX', 'CLAUDE_CODE', 'CODEX'])).toEqual([
      { value: 'claude_code', count: 1 },
      { value: 'codex', count: 2 },
    ])
    expect(meshFilterOptions(['aws', 'AWS'])).toEqual([])
  })

  test('a harness keeps its Agents and the Connections they use or ask for', () => {
    const chipped = chipMeshModel(chipModel, new Set(['claude_code']))
    expect(ids(chipped.agents)).toEqual(['claude'])
    expect(ids(chipped.connections)).toEqual(['aws', 'billing'])
    expect(chipped.edges.map(({ toKey }) => toKey)).toEqual(['connection:aws'])
  })

  test('harness chips add up, and none chosen leaves the model as it was', () => {
    const both = chipMeshModel(chipModel, new Set(['claude_code', 'codex']))
    expect(ids(both.agents)).toEqual(['claude', 'codex', 'idle'])
    expect(ids(both.connections)).toEqual(['aws', 'billing', 'orders'])
    expect(chipMeshModel(chipModel, new Set())).toBe(chipModel)
  })
})

describe('Agent mesh presentation helpers', () => {
  test('uses request credential context as the target label', () => {
    expect(
      meshRequestTargetLabel({
        id: 'request-1',
        kind: 'setup',
        status: 'pending',
        credentialName: 'S3 read only',
        createdAt: '2026-09-07T00:00:00Z',
        agent: { id: 'agent-1', name: 'Deploy bot' },
      })
    ).toBe('S3 read only')
  })

  test('formats age and bezier paths deterministically', () => {
    expect(meshRelativeAge('2026-09-07T00:00:00Z', Date.parse('2026-09-07T01:00:00Z'))).toBe(
      '1h ago'
    )
    expect(meshEdgePath({ x: 0, y: 10 }, { x: 100, y: 30 })).toBe('M 0 10 C 48 10, 52 30, 100 30')
  })

  test('the middle of a connector is a point on its curve', () => {
    const from = { x: 0, y: 10 }
    const to = { x: 100, y: 30 }
    // Halfway along the curve M 0 10 C 48 10, 52 30, 100 30.
    const halfway = (start: number, first: number, second: number, end: number) =>
      (start + 3 * first + 3 * second + end) / 8

    expect(meshEdgeMiddle(from, to)).toEqual({
      x: halfway(0, 48, 52, 100),
      y: halfway(10, 10, 30, 30),
    })
  })
})

describe('Agent mesh grant expiry', () => {
  const connection = { id: 'connection-1', name: 'AWS production', serviceType: 'aws' }
  const edgeOf = (grants: Array<{ expiresAt?: string | null }>) =>
    buildMeshModel({
      agents: [deployBot],
      workflows: [
        {
          id: 'workflow-1',
          name: 'Deploy',
          agentId: 'agent-1',
          grants: grants.map((grant) => ({ ...grant, connection })),
        },
      ],
    }).edges[0]

  test('a connector carries when its grant ends', () => {
    expect(edgeOf([{ expiresAt: '2026-12-09T15:00:00Z' }]).expiresAt).toBe('2026-12-09T15:00:00Z')
  })

  test.each([[undefined], [null], ['']])('a grant with no end (%p) gives none', (expiresAt) => {
    expect(edgeOf([{ expiresAt }]).expiresAt).toBeNull()
  })

  test('access through several grants ends with the last, or never when one has no end', () => {
    const sooner = { expiresAt: '2026-12-09T15:00:00Z' }
    const later = { expiresAt: '2026-12-11T15:00:00Z' }

    expect(edgeOf([later, sooner]).expiresAt).toBe(later.expiresAt)
    expect(edgeOf([sooner, {}, later]).expiresAt).toBeNull()
  })
})
