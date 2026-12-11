import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useMutation, useQuery } from '@apollo/client'
import {
  AgentActionApproveDialog,
  AgentActionReview,
  type AgentActionRequest,
} from '@/components/agents/AgentActionRequest'
import { decryptAsymmetric, randomFormattedKeyPair } from '@/utils/crypto/general'
import type { HttpDefinition } from '@/utils/agents/httpDefinition'
import { buttonNamed, click, field, settle, type } from './customConnectionTestKit'

jest.mock('@/graphql/mutations/agents/manageAgentAssets.gql', () => ({
  ApproveAgentRequestActionOp: 'approve',
  CreateCustomAgentConnectionOp: 'create',
  UpdateCustomAgentConnectionOp: 'update',
}))
jest.mock('@/graphql/queries/agents/getAgentSettings.gql', () => ({
  __esModule: true,
  default: Symbol('GetAgentSettings'),
}))
jest.mock('@/graphql/queries/syncing/getServerKey.gql', () => ({
  __esModule: true,
  default: Symbol('GetServerKey'),
}))
jest.mock('@apollo/client', () => ({
  ...jest.requireActual('@apollo/client'),
  useMutation: jest.fn(),
  useQuery: jest.fn(),
}))
jest.mock('@/components/common/GenericDialog', () =>
  jest.requireActual('./customConnectionTestKit').dialogMock()
)
jest.mock('@/components/agents/AgentSelect', () =>
  jest.requireActual('./customConnectionTestKit').selectMock()
)
jest.mock('@/components/agents/AgentDialogs', () => ({ ConfirmAgentAction: () => null }))
jest.mock('react-toastify', () => ({ toast: { error: jest.fn(), success: jest.fn() } }))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const SECRET = 'real-secret-value'

const current: HttpDefinition = {
  specVersion: 1,
  hosts: [{ match: 'exact', value: 'api.example.com', path: '/v1/*' }],
  fields: [{ name: 'token', kind: 'secret', source: { type: 'sealed' } }],
  injections: [
    {
      type: 'header',
      name: 'Authorization',
      prefix: 'Bearer ',
      field: 'token',
      whenAbsent: 'attach',
    },
  ],
  preset: 'bearer',
}
const withPath = (path: string): HttpDefinition => ({
  ...current,
  hosts: [{ match: 'exact', value: 'api.example.com', path }],
})
// The same host without its path: the secret could reach every path on it.
const noPath: HttpDefinition = {
  ...current,
  hosts: [{ match: 'exact', value: 'api.example.com' }],
}
// The same hosts, blocking a call without the header: nothing new for the Agent to read.
const blocking: HttpDefinition = {
  ...current,
  injections: [{ ...current.injections[0], whenAbsent: 'block' }],
}
const otherHost: HttpDefinition = {
  ...current,
  hosts: [{ match: 'exact', value: 'api.example.org', path: '/v1/*' }],
}

describe('reviewing a request that carries an action', () => {
  let container: HTMLDivElement
  let root: Root
  let approve: jest.Mock
  let server: { publicKey: string; privateKey: string }
  let connectionKey: { publicKey: string; privateKey: string }

  beforeAll(async () => {
    server = await randomFormattedKeyPair('hex')
    connectionKey = await randomFormattedKeyPair('hex')
  })

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    approve = jest
      .fn()
      .mockResolvedValue({ data: { approveAgentRequestAction: { runtimeAction: 'retry' } } })
    ;(useMutation as jest.Mock).mockReturnValue([approve, { loading: false }])
    ;(useQuery as jest.Mock).mockReturnValue({ data: { serverPublicKey: server.publicKey } })
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  const base = {
    id: 'request-1',
    status: 'pending',
    revision: 'request-v5',
    workflow: { name: 'Default' },
    agent: { name: 'Deploy Agent' },
  }
  const createRequest = (): AgentActionRequest => ({
    ...base,
    title: 'Add Connection: Example API',
    action: {
      type: 'agent_connection.create',
      version: 1,
      serviceType: 'http',
      name: 'Example API',
      definition: current,
    },
    actionReview: {
      type: 'agent_connection.create',
      title: 'Add Connection: Example API',
      requiresSecret: true,
      current: null,
      requested: { name: 'Example API', definition: current },
    },
    connection: null,
  })
  const updateRequest = (
    requested: HttpDefinition,
    requiresSecret: boolean
  ): AgentActionRequest => ({
    ...base,
    title: 'Change hosts on Example API',
    action: {
      type: 'agent_connection.update',
      version: 1,
      connectionId: 'connection-1',
      definition: requested,
    },
    actionReview: {
      type: 'agent_connection.update',
      title: 'Change hosts on Example API',
      requiresSecret,
      current: { name: 'Example API', definition: current },
      requested: { name: 'Example API', definition: requested },
    },
    connection: {
      id: 'connection-1',
      name: 'Example API',
      encryptionPublicKey: connectionKey.publicKey,
    },
  })
  const reaching = (
    request: AgentActionRequest,
    workflows: { name: string; agentName: string }[],
    hiddenWorkflowCount: number
  ): AgentActionRequest => {
    const review = request.actionReview as Record<string, any>
    return {
      ...request,
      actionReview: {
        ...review,
        current: { ...review.current, workflows, hiddenWorkflowCount },
      },
    }
  }
  const twoWorkflows = [
    { name: 'Default', agentName: 'Deploy Agent' },
    { name: 'Nightly', agentName: 'Ops Agent' },
  ]
  const overriding = (request: AgentActionRequest, overrides: unknown[]): AgentActionRequest => ({
    ...request,
    actionReview: { ...(request.actionReview as object), overrides },
  })
  const billing = {
    connectionId: 'connection-2',
    name: 'Billing API (read-only)',
    effect: 'block',
    rule: { class: 'delete' },
    hosts: [{ match: 'exact', value: 'api.example.com' }],
  }
  const OVERRIDES_BLOCK =
    'Approving this overrides a block: Billing API (read-only) blocks delete calls on api.example.com. The new Connection has no access rules.'
  const paragraph = (text: string) =>
    Array.from(container.querySelectorAll('p')).find((element) => element.textContent === text)
  const targetRequest = (type: string, requiresSecret: boolean): AgentActionRequest => ({
    ...base,
    title: type.endsWith('remove') ? 'Remove Example API from Default' : 'Update the secret',
    action: { type, version: 1, connectionId: 'connection-1' },
    actionReview: {
      type,
      title: 'Example',
      requiresSecret,
      current: { name: 'Example API', definition: current },
      requested: null,
    },
    connection: {
      id: 'connection-1',
      name: 'Example API',
      encryptionPublicKey: connectionKey.publicKey,
    },
  })

  const open = async (request: AgentActionRequest) => {
    await act(async () => root.render(<AgentActionApproveDialog request={request} />))
    await click(container, 'Review and approve')
  }
  const secretInputs = () =>
    Array.from(container.querySelectorAll<HTMLInputElement>('input[type="password"]'))
  const approved = async (label: string) => {
    await click(container, label)
    await settle(() => approve.mock.calls.length > 0)
    return approve.mock.calls[0][0].variables
  }
  const opened = async (ciphertext: string) =>
    JSON.parse(
      await decryptAsymmetric(ciphertext, connectionKey.privateKey, connectionKey.publicKey)
    )

  test('a new Connection is approved as filed, with the secret the reviewer enters', async () => {
    await open(createRequest())

    expect(container.textContent).toContain('Requested by the Agent')
    expect(container.textContent).toContain('api.example.com/v1/*')
    // Agents never set a secret: approving always asks for it.
    expect(secretInputs()).toHaveLength(1)
    expect(container.querySelector('section[aria-label="Secret"]')!.textContent).toContain(
      'the Phase proxy on the machine of anyone who runs a Workflow granted this Connection receives the secret'
    )
    expect(buttonNamed(container, 'Approve and create')!.disabled).toBe(true)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve and create')
    expect(variables).toMatchObject({
      requestId: 'request-1',
      expectedRevision: 'request-v5',
      resolutionNote: null,
    })
    // Untouched, so the request is applied as it stands.
    expect(variables).not.toHaveProperty('action')
    expect(Object.keys(variables.inputs).sort()).toEqual([
      'encryptionPublicKey',
      'sealedValue',
      'serverWrappedKey',
    ])
    expect(JSON.stringify(variables)).not.toContain(SECRET)
    const privateKey = await decryptAsymmetric(
      variables.inputs.serverWrappedKey,
      server.privateKey,
      server.publicKey
    )
    expect(
      JSON.parse(
        await decryptAsymmetric(
          variables.inputs.sealedValue,
          privateKey,
          variables.inputs.encryptionPublicKey
        )
      )
    ).toEqual({
      v: 1,
      hosts: [{ match: 'exact', value: 'api.example.com' }],
      fields: { token: SECRET },
    })
  })

  // The Agent names the fields. `constructor` is a name the backend accepts and every object has.
  test('a request whose secret field is named constructor is reviewed like any other', async () => {
    const named: HttpDefinition = {
      ...current,
      fields: [{ name: 'constructor', kind: 'secret', source: { type: 'sealed' } }],
      injections: [{ ...current.injections[0], field: 'constructor' }],
    }
    const request = createRequest()
    await open({
      ...request,
      action: { ...(request.action as object), definition: named },
      actionReview: {
        ...(request.actionReview as object),
        requested: { name: 'Example API', definition: named },
      },
    })

    expect(secretInputs()).toHaveLength(1)
    expect(secretInputs()[0].value).toBe('')
    const approveButton = buttonNamed(container, 'Approve and create')!
    expect(approveButton.disabled).toBe(true)
    expect(approveButton.title).toBe('Enter the secret for constructor.')
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve and create')
    const privateKey = await decryptAsymmetric(
      variables.inputs.serverWrappedKey,
      server.privateKey,
      server.publicKey
    )
    expect(
      JSON.parse(
        await decryptAsymmetric(
          variables.inputs.sealedValue,
          privateKey,
          variables.inputs.encryptionPublicKey
        )
      ).fields
    ).toEqual({ constructor: SECRET })
  })

  test('the reviewer can edit the request before approving it', async () => {
    await open(createRequest())
    await click(container, 'Edit request')
    await type(field(container, 'Connection name'), 'Example API (production)')
    await type(field(container, 'Path for host 1 (optional)'), '/v2/*')

    expect(container.textContent).toContain('Your edits')
    await type(secretInputs()[0], SECRET)
    const variables = await approved('Approve and create')

    expect(variables.action).toEqual({
      type: 'agent_connection.create',
      version: 1,
      serviceType: 'http',
      name: 'Example API (production)',
      definition: withPath('/v2/*'),
    })
    expect(Object.keys(variables.inputs).sort()).toEqual([
      'encryptionPublicKey',
      'sealedValue',
      'serverWrappedKey',
    ])
  })

  test('an edit can be reset to what the Agent requested', async () => {
    await open(createRequest())
    await click(container, 'Edit request')
    await type(field(container, 'Path for host 1 (optional)'), '/v2/*')
    expect(buttonNamed(container, 'Reset to the request')).toBeDefined()

    await click(container, 'Reset to the request')
    expect(container.textContent).toContain('Requested by the Agent')
    expect(field(container, 'Path for host 1 (optional)').value).toBe('/v1/*')
  })

  test('the environment variable name of a request is edited under Advanced', async () => {
    await open(createRequest())
    await click(container, 'Edit request')
    expect(() => field(container, 'Environment variable name (optional)')).toThrow()

    await click(container, 'Advanced')
    await type(field(container, 'Environment variable name (optional)'), 'EXAMPLE_API_KEY')
    expect(container.textContent).toContain('The variable your SDK or CLI reads its key from.')
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve and create')
    expect(variables.action.definition.fields).toEqual([
      { name: 'token', kind: 'secret', source: { type: 'sealed' }, env: 'EXAMPLE_API_KEY' },
    ])
  })

  test('a change that keeps the hosts and adds no text the Agent reads needs no secret', async () => {
    await open(updateRequest(blocking, false))

    expect(secretInputs()).toHaveLength(0)
    // The diff sets the request against the Connection as it is.
    expect(container.textContent).toContain('api.example.com/v1/*')

    const variables = await approved('Approve change')
    expect(variables).not.toHaveProperty('action')
    expect(variables).not.toHaveProperty('inputs')
  })

  test('a path taken away asks for the secret and says so', async () => {
    await open(updateRequest(noPath, true))

    expect(container.textContent).toContain('A host rule now covers paths it did not.')
    expect(secretInputs()).toHaveLength(1)
    expect(buttonNamed(container, 'Approve change')!.disabled).toBe(true)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables).not.toHaveProperty('action')
    expect(await opened(variables.inputs.sealedValue)).toEqual({
      v: 1,
      hosts: [{ match: 'exact', value: 'api.example.com' }],
      fields: { token: SECRET },
    })
  })

  test('an update names the Workflows it reaches, and counts those the viewer cannot see', async () => {
    await open(reaching(updateRequest(noPath, false), twoWorkflows, 2))

    expect(
      container.querySelector('section[aria-label="Requested change"]')!.textContent
    ).toContain(
      "This change applies to every Workflow granted this Connection: Default (Deploy Agent), Nightly (Ops Agent) and 2 more you can't access."
    )
  })

  test('an update reaching only Workflows the viewer cannot see says how many', async () => {
    await open(reaching(updateRequest(noPath, false), [], 1))

    expect(container.textContent).toContain(
      "This change applies to every Workflow granted this Connection: 1 Workflow you can't access."
    )
  })

  test('an update whose grants are not shown to the viewer names no Workflow', async () => {
    await open(updateRequest(noPath, false))

    expect(container.textContent).not.toContain('This change applies to every Workflow')
  })

  test('a new Connection that gets around a rule on another says so above Approve', async () => {
    await open(overriding(createRequest(), [billing]))

    const warning = paragraph(OVERRIDES_BLOCK)!
    expect(warning).toBeDefined()
    expect(
      warning.compareDocumentPosition(buttonNamed(container, 'Approve and create')!) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy()
    // It warns; approving stays possible once the secret is entered.
    await type(secretInputs()[0], SECRET)
    expect(buttonNamed(container, 'Approve and create')!.disabled).toBe(false)
  })

  test('an update that gets around a rule on another says calls through it follow its own', async () => {
    await open(overriding(updateRequest(otherHost, true), [{ ...billing, effect: 'ask' }]))

    expect(container.textContent).toContain(
      'Approving this overrides an ask: Billing API (read-only) asks before delete calls on api.example.com. Calls through Example API follow only its own access rules.'
    )
  })

  test('a rule on a Connection the viewer cannot see is mentioned without its name', async () => {
    await open(overriding(createRequest(), [{ connectionId: null, name: null }]))

    expect(container.textContent).toContain(
      "Approving this overrides a restriction on a Connection you can't access."
    )
  })

  test('nothing to override, no warning', async () => {
    await open(overriding(createRequest(), []))

    expect(container.textContent).not.toContain('Approving this overrides')
  })

  test('a new path asks for the secret, since the Agent reads it, and says so', async () => {
    await open(updateRequest(withPath('/v2/*'), true))

    expect(container.textContent).toContain('Text the Agent can read changed')
    expect(secretInputs()).toHaveLength(1)
    expect(buttonNamed(container, 'Approve change')!.disabled).toBe(true)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables).not.toHaveProperty('action')
    expect(Object.keys(variables.inputs)).toEqual(['sealedValue'])
    expect((await opened(variables.inputs.sealedValue)).fields).toEqual({ token: SECRET })
  })

  test('a change of hosts asks for the secret, sealed to the Connection over the new hosts', async () => {
    await open(updateRequest(otherHost, true))

    expect(container.textContent).toContain('The allowed hosts changed.')
    expect(secretInputs()).toHaveLength(1)
    expect(buttonNamed(container, 'Approve change')!.disabled).toBe(true)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables).not.toHaveProperty('action')
    expect(Object.keys(variables.inputs)).toEqual(['sealedValue'])
    expect(await opened(variables.inputs.sealedValue)).toEqual({
      v: 1,
      hosts: [{ match: 'exact', value: 'api.example.org' }],
      fields: { token: SECRET },
    })
  })

  test("the reviewer's own change of hosts asks for the secret too", async () => {
    await open(updateRequest(blocking, false))
    expect(secretInputs()).toHaveLength(0)

    await click(container, 'Edit request')
    await type(field(container, 'Host 1'), 'files.example.com')
    expect(secretInputs()).toHaveLength(1)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    // Neither the Agent nor the reviewer named one: the stored name stays.
    expect(variables.action).toEqual({
      type: 'agent_connection.update',
      version: 1,
      connectionId: 'connection-1',
      definition: {
        ...blocking,
        hosts: [{ match: 'exact', value: 'files.example.com', path: '/v1/*' }],
      },
    })
    expect((await opened(variables.inputs.sealedValue)).hosts).toEqual([
      { match: 'exact', value: 'files.example.com' },
    ])
  })

  test('an edited change carries the name the reviewer typed', async () => {
    await open(updateRequest(noPath, false))
    await click(container, 'Edit request')
    await type(field(container, 'Connection name'), 'Example API (files)')
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables.action.name).toBe('Example API (files)')
  })

  test('an edited change keeps a rename made while the request is open', async () => {
    const request = updateRequest(noPath, false)
    await open(request)
    await click(container, 'Edit request')
    await type(field(container, 'Host 1'), 'files.example.com')
    await type(secretInputs()[0], SECRET)
    const renamed = { name: 'Example API (v2)', definition: current }
    await act(async () =>
      root.render(
        <AgentActionApproveDialog
          request={{
            ...request,
            actionReview: {
              ...(request.actionReview as object),
              current: renamed,
              requested: { ...renamed, definition: noPath },
            },
          }}
        />
      )
    )

    const name = Array.from(container.querySelectorAll('h4')).find(
      (heading) => heading.textContent === 'Name'
    )!.nextElementSibling!
    expect(name.textContent).toContain('Unchanged: Name Example API (v2)')
    const variables = await approved('Approve change')
    expect(variables.action).not.toHaveProperty('name')
  })

  test("an edited change carries the name the Agent's request named", async () => {
    const request = updateRequest(noPath, false)
    await open({
      ...request,
      action: { ...(request.action as object), name: 'Example API' },
    } as AgentActionRequest)
    await click(container, 'Edit request')
    await type(field(container, 'Path for host 1 (optional)'), '/v3/*')
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables.action.name).toBe('Example API')
  })

  test("the reviewer's own new path asks for the secret before approving", async () => {
    await open(updateRequest(blocking, false))
    expect(secretInputs()).toHaveLength(0)

    await click(container, 'Edit request')
    await type(field(container, 'Path for host 1 (optional)'), '/v3/*')
    expect(container.textContent).toContain('Text the Agent can read changed')
    expect(secretInputs()).toHaveLength(1)
    expect(buttonNamed(container, 'Approve change')!.disabled).toBe(true)
    await type(secretInputs()[0], SECRET)

    const variables = await approved('Approve change')
    expect(variables.action.definition.hosts).toEqual([
      { match: 'exact', value: 'api.example.com', path: '/v3/*' },
    ])
    expect(Object.keys(variables.inputs)).toEqual(['sealedValue'])
  })

  test('a secret update carries only the newly sealed value', async () => {
    await open(targetRequest('agent_connection.secret_update', true))

    expect(container.textContent).toContain('enter a new secret for Example API')
    // Where the secret will be sent, as the Connection stands.
    const destination = container.querySelector('section[aria-label="Where the secret goes"]')
    expect(destination?.textContent).toContain('api.example.com/v1/*')
    expect(destination?.textContent).toContain('Authorization: Bearer <token>')
    expect(buttonNamed(container, 'Edit request')).toBeUndefined()
    await type(secretInputs()[0], 'next-secret-value')

    const variables = await approved('Update secret')
    expect(variables).not.toHaveProperty('action')
    expect(Object.keys(variables.inputs)).toEqual(['sealedValue'])
    expect(await opened(variables.inputs.sealedValue)).toEqual({
      v: 1,
      hosts: [{ match: 'exact', value: 'api.example.com' }],
      fields: { token: 'next-secret-value' },
    })
  })

  test('a secret update shows the port and plain HTTP before the secret is entered', async () => {
    const internal: HttpDefinition = {
      ...current,
      hosts: [{ match: 'exact', value: 'internal.example.org', port: 8080, path: '/hook/*' }],
      allowPlainHttp: true,
    }
    const request = targetRequest('agent_connection.secret_update', true)
    await open({
      ...request,
      actionReview: {
        ...(request.actionReview as object),
        current: { name: 'Example API', definition: internal },
      },
    })

    const destination = container.querySelector('section[aria-label="Where the secret goes"]')
    expect(destination?.textContent).toContain('internal.example.org:8080/hook/*')
    expect(destination?.textContent).toContain('Plain HTTP allowed')
    expect(buttonNamed(container, 'Update secret')!.disabled).toBe(true)
  })

  test('a removal needs no inputs at all', async () => {
    await open(targetRequest('agent_connection.remove', false))

    expect(container.textContent).toContain("Removes the Default Workflow's access to Example API")
    expect(secretInputs()).toHaveLength(0)
    const note = container.querySelector('textarea')!
    await type(note, 'No longer needed.')

    const variables = await approved('Approve removal')
    expect(variables).toEqual({
      requestId: 'request-1',
      expectedRevision: 'request-v5',
      resolutionNote: 'No longer needed.',
    })
  })

  test('refuses to approve a request that changed during the review', async () => {
    const request = updateRequest(withPath('/v2/*'), false)
    await open(request)
    await act(async () =>
      root.render(<AgentActionApproveDialog request={{ ...request, revision: 'request-v6' }} />)
    )

    expect(container.textContent).toContain('This request changed while you were reviewing it')
    expect(buttonNamed(container, 'Approve change')!.disabled).toBe(true)
    expect(approve).not.toHaveBeenCalled()
  })

  test('a requested definition that cannot be read keeps Approve disabled, with that reason', async () => {
    const request = updateRequest(withPath('/v2/*'), false)
    await open({
      ...request,
      actionReview: {
        ...(request.actionReview as object),
        requested: { name: 'Example API', definition: { not: 'a definition' } },
      },
    } as AgentActionRequest)

    expect(container.textContent).toContain('The requested definition cannot be read.')
    expect(container.textContent).not.toContain('changes nothing')
    const button = buttonNamed(container, 'Approve change')!
    expect(button.disabled).toBe(true)
    expect(button.title).toBe('The requested definition cannot be read.')
    await act(async () => button.click())
    expect(approve).not.toHaveBeenCalled()
  })

  test('shows the server refusal and keeps the dialog open', async () => {
    approve.mockRejectedValue(
      new Error('The Connection changed after this request was made; start a new request')
    )
    await open(updateRequest(blocking, false))
    await click(container, 'Approve change')
    await settle(() => approve.mock.calls.length > 0)
    await settle(() => !!container.querySelector('[role="alert"]'))

    expect(container.querySelector('[role="alert"]')!.textContent).toContain(
      'The Connection changed after this request was made'
    )
  })

  test('resetting to the request clears a secret typed for an edited host', async () => {
    await open(createRequest())
    await click(container, 'Edit request')
    await type(field(container, 'Host 1'), 'api.production.example.com')
    await type(secretInputs()[0], 'production-token-value')
    await click(container, 'Reset to the request')
    expect(field(container, 'Host 1').value).toBe('api.example.com')
    expect(secretInputs()[0].value).toBe('')
  })

  describe('on the request card', () => {
    const show = async (request: AgentActionRequest) =>
      act(async () => root.render(<AgentActionReview request={request} />))

    test('a pending change shows what is added, removed and changed', async () => {
      await show(updateRequest(otherHost, true))

      expect(container.textContent).toContain('Requested change')
      const hosts = Array.from(container.querySelectorAll('li')).map((item) => item.textContent)
      expect(hosts).toContain('+Added: api.example.org/v1/*')
      expect(hosts).toContain('−Removed: api.example.com/v1/*')
      expect(container.textContent).toContain('Approving this asks you for the secret.')
    })

    test('a pending request that gets around a rule on another Connection warns', async () => {
      await show(overriding(createRequest(), [billing]))

      expect(container.querySelector('section')!.textContent).toContain(OVERRIDES_BLOCK)
      await show(createRequest())
      expect(container.textContent).not.toContain('Approving this overrides')
    })

    test('a pending change names the Workflows it reaches', async () => {
      await show(reaching(updateRequest(otherHost, true), twoWorkflows, 0))

      expect(container.textContent).toContain(
        'This change applies to every Workflow granted this Connection: Default (Deploy Agent) and Nightly (Ops Agent).'
      )
    })

    test('an approved one shows what was applied and how it was approved', async () => {
      const request = updateRequest(withPath('/v2/*'), false)
      await show({
        ...request,
        status: 'approved',
        appliedAction: { ...(request.action as object), definition: withPath('/v3/*') },
        approval: { version: 1, assurance: 'session' },
      })

      expect(container.textContent).toContain('Applied action')
      expect(container.textContent).toContain('Edited by the reviewer')
      expect(container.textContent).toContain('api.example.com/v3/*')
      expect(container.textContent).toContain('Approved with a signed-in Console session.')
    })

    test('an applied action without its definition does not show the requested one instead', async () => {
      const request = updateRequest(withPath('/v2/*'), false)
      await show({
        ...request,
        status: 'approved',
        // As a viewer who cannot read the Connection gets it: the live definition left out.
        appliedAction: {
          type: 'agent_connection.update',
          version: 1,
          connectionId: 'connection-1',
        },
      })

      expect(container.textContent).toContain('Applied action')
      expect(container.textContent).not.toContain('api.example.com/v2/*')
    })

    test('a denied one keeps the request, with no approval line', async () => {
      await show({ ...updateRequest(withPath('/v2/*'), false), status: 'denied' })

      expect(container.textContent).toContain('Requested change')
      expect(container.textContent).toContain('api.example.com/v2/*')
      expect(container.textContent).not.toContain('Approved with')
    })

    test('a requested definition that cannot be read is not shown as changing nothing', async () => {
      const request = updateRequest(otherHost, false)
      const unreadable = {
        ...request,
        actionReview: {
          ...(request.actionReview as object),
          requested: { name: 'Example API', definition: { not: 'a definition' } },
        },
      }
      await show(unreadable)

      expect(container.textContent).toContain('The requested definition cannot be read.')
      expect(container.textContent).not.toContain('changes nothing')
    })

    test('an action whose target is gone says so', async () => {
      await show({ ...updateRequest(withPath('/v2/*'), false), actionReview: null })

      expect(container.textContent).toContain('can no longer be reviewed')
    })
  })
})
