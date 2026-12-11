import {
  blockedHostConnectionCandidate,
  blockedHostConnectionCandidates,
  agentConnectionTakesHostOverride,
  describePolicyRule,
  agentEventAuthority,
  agentEventLateLabel,
  agentEventRepeatsLabel,
  mergeAgentEventRows,
  newestAgentEventSequence,
  type AgentEventRow,
  type AgentEventWorkflow,
} from '@/components/agents/AgentEventLogUtils'

const event = (ingestSeq: string, eventId: string, outcome = 'ok'): AgentEventRow => ({
  ingestSeq,
  eventId,
  proxyCreatedAt: '2026-07-12T00:00:00Z',
  ingestedAt: '2026-07-12T00:00:01Z',
  eventType: 'proxy_request',
  protocol: 'http',
  outcome,
})

describe('Agent event cursor window', () => {
  test('deduplicates rows, applies newer payloads, and keeps cursor order', () => {
    const merged = mergeAgentEventRows(
      [event('3', 'event-3'), event('1', 'event-1')],
      [event('2', 'event-2'), event('3', 'event-3', 'updated')]
    )

    expect(merged.map((row) => row.ingestSeq)).toEqual(['1', '2', '3'])
    expect(merged[2].outcome).toBe('updated')
  })

  test('orders rows by event time, not ingest order', () => {
    const at = (ingestSeq: string, eventId: string, proxyCreatedAt: string) => ({
      ...event(ingestSeq, eventId),
      proxyCreatedAt,
    })
    const merged = mergeAgentEventRows(
      [at('1', 'late-batch', '2026-07-12T00:05:00Z')],
      [at('2', 'earliest', '2026-07-12T00:01:00Z'), at('3', 'latest', '2026-07-12T00:09:00Z')]
    )

    expect(merged.map((row) => row.eventId)).toEqual(['earliest', 'late-batch', 'latest'])
  })

  test('compares insertion sequences without losing 64-bit precision', () => {
    const merged = mergeAgentEventRows(
      [],
      [event('9007199254740994', 'later'), event('9007199254740993', 'earlier')]
    )

    expect(merged.map((row) => row.eventId)).toEqual(['earlier', 'later'])
  })

  test('finds the newest sequence for the live tail without losing precision', () => {
    expect(newestAgentEventSequence([])).toBe('0')
    expect(
      newestAgentEventSequence([
        event('9007199254740993', 'a'),
        event('9007199254740995', 'b'),
        event('9007199254740994', 'c'),
      ])
    ).toBe('9007199254740995')
  })

  test('caps the visible window to the newest rows', () => {
    const merged = mergeAgentEventRows(
      [event('1', 'event-1'), event('2', 'event-2')],
      [event('3', 'event-3'), event('4', 'event-4')],
      2
    )

    expect(merged.map((row) => row.eventId)).toEqual(['event-3', 'event-4'])
  })
})

describe('blocked host actions', () => {
  const workflows: AgentEventWorkflow[] = [
    {
      id: 'workflow-1',
      name: 'Default',
      connections: [
        { id: 'connection-1', name: 'AWS', hostRulesVersion: 'version-1' },
        { id: 'connection-1', name: 'AWS', hostRulesVersion: 'version-1' },
      ],
    },
  ]
  const blockedHostEvent: AgentEventRow = {
    ...event('42', 'event-42', 'denied'),
    eventType: 'request',
    protocol: 'http',
    proxyDecision: 'BLOCK',
    reason: 'lockdown_unbound_host',
    host: 'ssmmessages.eu-central-1.amazonaws.com',
    port: 443,
    workflow: { id: 'workflow-1', name: 'Default' },
  }

  test('selects the only unique granted connection for an unbound host denial', () => {
    expect(blockedHostConnectionCandidate(blockedHostEvent, workflows)?.id).toBe('connection-1')
  })

  test('does not choose a connection when the workflow has multiple connections', () => {
    const withMultiple = [
      {
        ...workflows[0],
        connections: [
          ...workflows[0].connections,
          { id: 'connection-2', name: 'Other', hostRulesVersion: 'version-2' },
        ],
      },
    ]

    expect(blockedHostConnectionCandidate(blockedHostEvent, withMultiple)).toBeNull()
    expect(blockedHostConnectionCandidates(blockedHostEvent, withMultiple)).toHaveLength(2)
  })

  test.each([
    { reason: 'credential_swap_failed' },
    { proxyDecision: 'ALLOW' },
    { outcome: 'ok' },
    { protocol: 'postgres' },
    { port: null },
    { eventType: 'runtime' },
  ])('does not offer host changes for unrelated events: %o', (change) => {
    expect(blockedHostConnectionCandidates({ ...blockedHostEvent, ...change }, workflows)).toEqual(
      []
    )
  })

  test('does not treat an already-bound event as an unbound host denial', () => {
    expect(
      blockedHostConnectionCandidates(
        { ...blockedHostEvent, connection: { id: 'connection-1', name: 'AWS' } },
        workflows
      )
    ).toEqual([])
  })

  test('formats the exact destination authority, including IPv6', () => {
    expect(agentEventAuthority(blockedHostEvent)).toBe('ssmmessages.eu-central-1.amazonaws.com:443')
    expect(agentEventAuthority({ host: '2001:db8::1', port: 8443 })).toBe('[2001:db8::1]:8443')
  })

  test('only a service whose hosts are an optional override is offered Allow host', () => {
    const modes = new Map<string, string | null | undefined>([
      ['aws', 'optional_override'],
      ['postgres', 'required_endpoint'],
      ['github', 'credential_endpoint'],
      ['vercel', 'fixed'],
    ])
    expect(agentConnectionTakesHostOverride('AWS', modes)).toBe(true)
    for (const serviceType of ['postgres', 'github', 'vercel', 'unknown', 'http'])
      expect(agentConnectionTakesHostOverride(serviceType, modes)).toBe(false)
    // Fails closed until the service templates have loaded.
    expect(agentConnectionTakesHostOverride('aws', new Map())).toBe(false)
  })

  test('describes the rule that decided a call: Default, a class, or a method and path', () => {
    expect(describePolicyRule('default')).toBe('Default')
    expect(describePolicyRule({ class: 'delete', effect: 'block' })).toBe('Delete calls: Block')
    expect(
      describePolicyRule({ match: { methods: ['POST'], path: '/v1/x/*' }, effect: 'ask' })
    ).toBe('POST /v1/x/*: Ask')
  })

  test('counts the identical calls an event stands for, when it records a whole number above zero', () => {
    expect(agentEventRepeatsLabel({ detail: { repeats: 3 } })).toBe('+3 more like this')
    expect(agentEventRepeatsLabel({ detail: { repeats: 1 } })).toBe('+1 more like this')
    for (const detail of [
      null,
      undefined,
      {},
      { repeats: 0 },
      { repeats: -2 },
      { repeats: 1.5 },
      { repeats: '3' },
      { repeats: null },
      { repeats: true },
    ])
      expect(agentEventRepeatsLabel({ detail })).toBe('')
  })

  test('says an event was received after access ended only when the Console marked it so', () => {
    expect(agentEventLateLabel({ detail: { received_after_access_ended: true } })).toBe(
      'Received after access ended'
    )
    for (const detail of [
      null,
      undefined,
      {},
      { received_after_access_ended: false },
      { received_after_access_ended: 'true' },
      { receivedAfterAccessEnded: true },
    ])
      expect(agentEventLateLabel({ detail })).toBe('')
  })
})
