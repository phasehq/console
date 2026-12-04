import { readFileSync } from 'fs'
import { join } from 'path'

jest.mock('cross-fetch', () => ({
  ...jest.requireActual('cross-fetch'),
  __esModule: true,
  default: jest.fn(),
}))
jest.mock('axios', () => ({
  __esModule: true,
  default: { post: jest.fn(), isAxiosError: jest.fn(() => true) },
}))
jest.mock('posthog-js', () => ({ __esModule: true, default: { reset: jest.fn() } }))
jest.mock('react-toastify', () => ({ toast: { error: jest.fn() } }))

const queryText = (file: string) =>
  readFileSync(join(__dirname, '../../graphql/queries/secrets', file), 'utf8')

/**
 * A secret event names the Agent that acted, and the Workflow and token it acted through.
 * The Agent's ID is the same on every one of its events, but the Workflow and token belong
 * to the event. The cache must not fold the events of one Agent into a single entry, or
 * every row shows the Workflow and token of whichever row was written last.
 */
describe('the Agent on a secret event', () => {
  let clientModule: typeof import('@/apollo/client')
  let gql: typeof import('@apollo/client').gql
  let warn: jest.SpyInstance
  let error: jest.SpyInstance

  beforeEach(() => {
    jest.resetModules()
    process.env.NEXT_PUBLIC_BACKEND_API_BASE = 'https://console.example.com/service'
    const { Response } = jest.requireActual('cross-fetch')
    require('cross-fetch').default.mockResolvedValue(
      new Response(JSON.stringify({ csrfToken: 'token' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    )
    jest.spyOn(console, 'log').mockImplementation(() => {})
    warn = jest.spyOn(console, 'warn').mockImplementation(() => {})
    error = jest.spyOn(console, 'error').mockImplementation(() => {})
    clientModule = require('@/apollo/client')
    gql = require('@apollo/client').gql
  })

  afterEach(() => {
    clientModule.graphQlClient.stop()
    jest.restoreAllMocks()
  })

  const cache = () => clientModule.graphQlClient.cache

  const ref = (kind: string, name: string | null) =>
    name && { __typename: 'SecretEventAgentRefType', id: `${kind}-${name}`, name }
  // One Agent throughout: only the Workflow and token differ from event to event.
  const agent = (workflow: string | null, token: string | null) => ({
    __typename: 'SecretEventAgentType',
    id: 'agent-1',
    name: 'Deploy Agent',
    harnessType: 'codex',
    deleted: false,
    workflow: ref('workflow', workflow),
    token: ref('token', token),
  })
  const event = (id: string, workflow: string | null, token: string | null) => ({
    __typename: 'SecretEventType',
    id,
    path: '/',
    key: 'DATABASE_URL',
    value: 'ciphertext',
    version: 1,
    comment: '',
    timestamp: '2026-12-01T10:00:00+00:00',
    ipAddress: null,
    userAgent: null,
    actorDeleted: false,
    user: null,
    agent: agent(workflow, token),
    serviceToken: null,
    serviceAccount: null,
    eventType: 'R',
  })
  const EVENTS: Array<[string, string | null, string | null]> = [
    ['event-1', 'Deploys', 'ci-runner'],
    ['event-2', 'Reviews', 'laptop'],
    // An event from before the Workflow and token were recorded.
    ['event-3', null, null],
    ['event-4', 'Deploys', 'laptop'],
  ]
  const through = (rows: any[]) =>
    rows.map((row) => [row.id, row.agent.workflow?.name ?? null, row.agent.token?.name ?? null])

  it('keeps the Workflow and token of each row in the secret logs', () => {
    const query = gql(queryText('getAppSecretsLogs.gql'))
    const variables = { appId: 'app-1' }
    const logs = EVENTS.map(([id, workflow, token]) => ({
      ...event(id, workflow, token),
      serviceAccountToken: null,
      environment: {
        __typename: 'EnvironmentType',
        id: 'env-1',
        envType: 'PROD',
        name: 'Production',
      },
      secret: { __typename: 'SecretType', id: 'secret-1', path: '/' },
    }))

    cache().writeQuery({
      query,
      variables,
      data: {
        secretLogs: { __typename: 'SecretLogsResponseType', logs, count: logs.length },
        environmentKeys: [],
      },
    })

    const read = cache().readQuery<any>({ query, variables })
    expect(through(read.secretLogs.logs)).toEqual(EVENTS)
    expect(warn).not.toHaveBeenCalled()
    expect(error).not.toHaveBeenCalled()
  })

  it('keeps the Workflow and token of each version in a secret’s history', () => {
    const query = gql(queryText('getSecretHistory.gql'))
    const variables = { appId: 'app-1', envId: 'env-1', id: 'secret-1' }
    const history = EVENTS.map(([id, workflow, token]) => ({
      ...event(id, workflow, token),
      type: 'secret',
      tags: [],
    }))

    cache().writeQuery({
      query,
      variables,
      data: {
        secrets: [{ __typename: 'SecretType', id: 'secret-1', rotatingSecretId: null, history }],
        environmentKeys: [],
      },
    })

    const read = cache().readQuery<any>({ query, variables })
    expect(through(read.secrets[0].history)).toEqual(EVENTS)
    expect(warn).not.toHaveBeenCalled()
    expect(error).not.toHaveBeenCalled()
  })

  it('takes a later answer for the same events as it is', () => {
    const query = gql(queryText('getAppSecretsLogs.gql'))
    const variables = { appId: 'app-1' }
    const write = (events: typeof EVENTS) =>
      cache().writeQuery({
        query,
        variables,
        data: {
          secretLogs: {
            __typename: 'SecretLogsResponseType',
            count: events.length,
            logs: events.map(([id, workflow, token]) => ({
              ...event(id, workflow, token),
              serviceAccountToken: null,
              environment: {
                __typename: 'EnvironmentType',
                id: 'env-1',
                envType: 'PROD',
                name: 'Production',
              },
              secret: { __typename: 'SecretType', id: 'secret-1', path: '/' },
            })),
          },
          environmentKeys: [],
        },
      })

    // As a poll writes its answer over the last one.
    write(EVENTS)
    write(EVENTS.slice(0, 2))

    const read = cache().readQuery<any>({ query, variables })
    expect(through(read.secretLogs.logs)).toEqual(EVENTS.slice(0, 2))
    expect(warn).not.toHaveBeenCalled()
    expect(error).not.toHaveBeenCalled()
  })
})
