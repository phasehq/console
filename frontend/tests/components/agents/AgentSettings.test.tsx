import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { AgentSettings } from '@/components/agents/AgentSettings'
import { CREDENTIAL_FORMATS } from '@/utils/agents/credentialFormats'
import { FORMAT_CANARY, FORMAT_CANARY_TRY } from '@/utils/agents/tryPrompts'

jest.mock('@/components/agents/AgentDialogs', () => ({
  AgentHarnessDialog: () => null,
  AgentNameField: ({ agent }: { agent: { name: string } }) => <span>{agent.name}</span>,
  DeleteAgentDialog: () => null,
}))
jest.mock('@/components/common/CopyButton', () => ({
  __esModule: true,
  default: ({ value, children }: { value: string; children?: React.ReactNode }) => (
    <button type="button" data-copies={value}>
      {children}
    </button>
  ),
}))
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: any) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}))
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

describe('AgentSettings leak protection', () => {
  let container: HTMLDivElement
  let root: Root
  const onToggleFormats = jest.fn()

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    container.remove()
    jest.clearAllMocks()
  })

  const render = async (props: Partial<React.ComponentProps<typeof AgentSettings>> = {}) => {
    await act(async () => {
      root.render(
        <AgentSettings
          agent={{ id: 'agent-1', name: 'Deploy bot', harnessType: 'claude_code' }}
          active
          canUpdate
          canDelete={false}
          updating={false}
          logsHref="/acme/agents/agent-1/logs"
          onToggleStatus={jest.fn()}
          onToggleFormats={onToggleFormats}
          onDeleted={jest.fn()}
          {...props}
        />
      )
    })
  }

  const section = () =>
    container.querySelector<HTMLElement>('section[aria-label="Leak protection"]')!
  const formatsSwitch = () => section().querySelector<HTMLButtonElement>('button[role="switch"]')!

  test('secrets stored in Phase are always looked for; known credential formats start off', async () => {
    await render()

    expect(section().textContent).toContain(
      'Secrets stored in PhasePhase keeps an inventory of the secrets the Phase CLI fetches'
    )
    expect(section().textContent).toContain("Phase's own tokens are always replaced too.")
    const docs = section().querySelector<HTMLAnchorElement>('a[target="_blank"]')!
    expect(docs.getAttribute('href')).toBe('https://docs.phase.dev/cli/ai#which-values-phase-knows')
    expect(section().textContent).toContain('Always on')
    // What is looked for, and what is left alone, is spelled out.
    expect(section().textContent).toContain('Secret typesSecretSealedDynamic')
    expect(section().textContent).toContain('Value length12 characters or more, up to 64 KB.')
    expect(section().textContent).toContain('Not replacedConfig values, values shorter than 12')
    // One switch only: nothing turns the secrets stored in Phase off.
    expect(section().querySelectorAll('button[role="switch"]')).toHaveLength(1)
    expect(formatsSwitch().textContent).toBe('Known credential formats')
    expect(formatsSwitch().getAttribute('aria-checked')).toBe('false')
  })

  test('the switch shows what the Agent has, and asks for the other', async () => {
    await render({
      agent: {
        id: 'agent-1',
        name: 'Deploy bot',
        harnessType: 'claude_code',
        detectCredentialFormats: true,
      },
    })
    expect(formatsSwitch().getAttribute('aria-checked')).toBe('true')

    await act(async () => formatsSwitch().click())
    expect(onToggleFormats).toHaveBeenCalledTimes(1)
  })

  test('a member who cannot update the Agent sees the switch and cannot move it', async () => {
    await render({ canUpdate: false })

    expect(formatsSwitch().disabled).toBe(true)
    await act(async () => formatsSwitch().click())
    expect(onToggleFormats).not.toHaveBeenCalled()
  })

  test('lists every format, and a value to check the switch with', async () => {
    await render()

    for (const name of CREDENTIAL_FORMATS.flatMap(({ formats }) => formats))
      expect(section().textContent).toContain(name)
    expect(section().querySelector('[data-copies]')!.getAttribute('data-copies')).toBe(
      FORMAT_CANARY_TRY.prompt
    )
    expect(FORMAT_CANARY_TRY.prompt).toContain(FORMAT_CANARY)
    // Never what the value is replaced with: a model told that could answer it unread.
    expect(section().textContent).not.toContain('phase_formats_working')
    expect(section().querySelector('a[href="/acme/agents/agent-1/logs"]')).not.toBeNull()
  })
})
