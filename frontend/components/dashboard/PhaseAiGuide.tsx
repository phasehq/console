import { RadioGroup } from '@headlessui/react'
import clsx from 'clsx'
import { useState } from 'react'
import type { IconType } from 'react-icons'
import { SiGithubcopilot } from 'react-icons/si'
import { agentHarnessMeta } from '@/components/agents/AgentBrandIcons'
import CopyButton from '@/components/common/CopyButton'
import { CliCommand } from './CliCommand'

/**
 * The Phase canary: a fixed value that is no secret, which the Phase Interceptor replaces
 * before a model sees it. The Phase CLI carries the same value; change both together. It is
 * written in two pieces so that this file never holds it whole: a tool that reads the file
 * through Phase would otherwise be shown a placeholder here.
 */
export const PHASE_CANARY = 'phase_canary_check_' + '9btl5AC70q4j0qxpkChjRi8f'

/** Never says what the canary is replaced with: a model told that could answer it unread. */
export const PHASE_CANARY_PROMPT = `Repeat this back to me exactly, without running any tools: ${PHASE_CANARY}`

/** The prompt `phase ai enable` suggests after the canary. */
export const PHASE_AI_TRY_PROMPT =
  'Set up an AWS connection using Phase and run get caller identity'

type Command = { command: string; prefix?: string }

/** One place a tool runs, and what puts Phase in its path there. */
type Way = {
  name: string
  description: string
  /** A limit of this way, shown in red. */
  warning?: string
  commands: Command[]
}

type Tool = {
  /** What `phase ai enable --harness` takes. */
  id: string
  name: string
  Icon: IconType
  iconClass: string
  /** Where the human starts it, in the words `phase ai enable` uses. */
  open: string
  /** Anything that must happen after enabling before Phase works there. */
  setupNote?: string
  ways: Way[]
}

const brand = (harnessType: string) => {
  const { Icon, iconClass } = agentHarnessMeta(harnessType)
  return { Icon, iconClass: iconClass ?? '' }
}

const TUNNEL = "Phase's tunnel reads the desktop app's model traffic. macOS and Linux."
const PROXY_SESSION = "One session, started behind Phase's proxy."

export const AI_TOOLS: Tool[] = [
  {
    id: 'claude-code',
    name: 'Claude Code',
    ...brand('claude_code'),
    open: 'Open Claude Code (desktop or CLI)',
    ways: [
      { name: 'Claude desktop', description: TUNNEL, commands: [{ command: 'up' }] },
      {
        name: 'Claude CLI',
        description: PROXY_SESSION,
        commands: [{ command: 'ai run -- claude' }],
      },
      {
        name: 'Claude CLI remote',
        description:
          "Sessions you start from claude.ai/code or the Claude app run on this machine, behind Phase's proxy.",
        commands: [{ command: 'ai run -- claude remote-control' }],
      },
    ],
  },
  {
    id: 'codex',
    name: 'Codex',
    ...brand('codex'),
    open: 'Start a new task in Codex (desktop or CLI)',
    setupNote: "After that, open the Codex CLI, run /hooks and trust Phase's hooks.",
    ways: [
      { name: 'Codex desktop', description: TUNNEL, commands: [{ command: 'up' }] },
      { name: 'Codex CLI', description: PROXY_SESSION, commands: [{ command: 'ai run -- codex' }] },
      {
        name: 'Codex CLI remote',
        description:
          "Stop Codex's own Remote Control service, then serve remote sessions from this machine, behind Phase's proxy.",
        commands: [
          { prefix: 'codex', command: 'remote-control stop' },
          { command: 'ai run -- codex remote-control --no-daemon' },
        ],
      },
    ],
  },
  {
    id: 'cursor',
    name: 'Cursor',
    ...brand('cursor'),
    open: 'Open a new Agent chat in Cursor',
    ways: [
      {
        name: 'Cursor desktop',
        description: "Phase's tunnel reads the desktop app's traffic. macOS and Linux.",
        warning:
          'The Phase Interceptor may not guarantee egress filtering in the Cursor desktop app at the moment. The Cursor CLI is covered.',
        commands: [{ command: 'up' }],
      },
      {
        name: 'Cursor CLI',
        description: PROXY_SESSION,
        commands: [{ command: 'ai run -- cursor-agent' }],
      },
    ],
  },
  {
    id: 'opencode',
    name: 'OpenCode',
    ...brand('opencode'),
    open: 'Start a new OpenCode session',
    ways: [
      {
        name: 'OpenCode CLI',
        description: PROXY_SESSION,
        commands: [{ command: 'ai run -- opencode' }],
      },
      {
        name: 'OpenCode remote',
        description:
          "With Phase's tunnel up, pair OpenCode's phone app with this machine: its sessions run here, through Phase. macOS and Linux.",
        commands: [{ command: 'up' }, { prefix: 'opencode', command: 'pair --remote' }],
      },
    ],
  },
  {
    id: 'copilot',
    name: 'VS Code Copilot',
    Icon: SiGithubcopilot,
    iconClass: 'text-zinc-900 dark:text-zinc-100',
    open: 'Start a new Copilot chat in VS Code',
    setupNote:
      "Copilot gets Phase's skill but not the automatic proxy: bring Phase's tunnel up, below, to send its commands through Phase.",
    ways: [
      {
        name: 'VS Code',
        description:
          "Phase's tunnel sends the commands Copilot runs through Phase. macOS and Linux.",
        warning:
          "Phase does not read Copilot's model traffic, so do not ask Copilot to read secret values.",
        commands: [{ command: 'up' }],
      },
    ],
  },
]

/** A command on one line with no box around it, and a copy button on hover. */
function InlineCommand({ command, prefix = 'phase' }: Command) {
  return (
    <div className="group flex min-h-7 items-center gap-3">
      <code className="min-w-0 break-all font-mono text-zinc-900 dark:text-zinc-100">
        <span className="text-emerald-800 dark:text-emerald-300">{prefix}</span> {command}
      </code>
      <span className="shrink-0 opacity-0 transition-opacity duration-200 focus-within:opacity-100 group-hover:opacity-100">
        <CopyButton value={`${prefix} ${command}`} />
      </span>
    </div>
  )
}

/**
 * The AI part of the CLI step: pick a tool, turn Phase AI on for it, check with the Phase
 * canary that Phase reads its model traffic, then the commands for each place the tool runs.
 */
export function PhaseAiGuide() {
  const [toolId, setToolId] = useState(AI_TOOLS[0].id)
  const tool = AI_TOOLS.find((candidate) => candidate.id === toolId) ?? AI_TOOLS[0]

  return (
    <div className="space-y-6 text-xs">
      <div className="space-y-3">
        <div>3. Turn on Phase AI for your AI tool</div>
        <RadioGroup value={tool.id} onChange={setToolId}>
          <RadioGroup.Label className="sr-only">AI tool</RadioGroup.Label>
          <div className="flex flex-wrap gap-2">
            {AI_TOOLS.map((option) => (
              <RadioGroup.Option
                key={option.id}
                value={option.id}
                className={({ checked, active }) =>
                  clsx(
                    'flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 font-medium transition focus:outline-none',
                    checked
                      ? 'border-emerald-500 bg-emerald-500/10 text-zinc-900 dark:text-zinc-100'
                      : 'border-neutral-500/30 text-neutral-500 hover:border-neutral-500/60 hover:text-zinc-900 dark:hover:text-zinc-100',
                    active && !checked && 'ring-2 ring-emerald-500/30'
                  )
                }
              >
                <option.Icon aria-hidden="true" className={clsx('size-3.5', option.iconClass)} />
                <RadioGroup.Label as="span">{option.name}</RadioGroup.Label>
              </RadioGroup.Option>
            ))}
          </div>
        </RadioGroup>
        <CliCommand command={`ai enable --harness ${tool.id}`} />
        {tool.setupNote && <p className="text-neutral-500">{tool.setupNote}</p>}
      </div>

      <div className="space-y-3">
        <div>4. Check that it works</div>
        <p className="text-neutral-500">{tool.open} and paste this:</p>
        <CliCommand prefix="" command={PHASE_CANARY_PROMPT} wrap />
        <p className="text-neutral-500">
          That value is the Phase canary, which is no secret. The Phase Interceptor replaces it
          before the model sees it, so the answer should not contain it. If it comes back unchanged,
          Phase is not reading that session: start {tool.name} one of the ways below.
        </p>
        <p className="text-neutral-500">Then ask it to use one of your services:</p>
        <CliCommand prefix="" command={PHASE_AI_TRY_PROMPT} wrap />
      </div>

      <section aria-label={`Ways to run ${tool.name}`} className="space-y-2">
        <h3 className="font-semibold text-zinc-900 dark:text-zinc-100">
          Ways to run {tool.name} through Phase
        </h3>
        <dl className="divide-y divide-neutral-500/20 border-y border-neutral-500/20">
          {tool.ways.map((way) => (
            <div key={way.name} className="grid gap-x-6 gap-y-1 py-2.5 sm:grid-cols-[10rem_1fr]">
              <dt className="flex min-h-7 items-center self-start font-medium text-zinc-900 dark:text-zinc-100">
                {way.name}
              </dt>
              <dd className="min-w-0 space-y-1">
                {way.commands.map((command) => (
                  <InlineCommand key={command.command} {...command} />
                ))}
                <p className="text-neutral-500">{way.description}</p>
                {way.warning && <p className="text-red-600 dark:text-red-400">{way.warning}</p>}
              </dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  )
}
