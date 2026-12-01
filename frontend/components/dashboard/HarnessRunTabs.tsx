import { Tab } from '@headlessui/react'
import clsx from 'clsx'
import { Fragment, ReactNode } from 'react'
import { Alert } from '../common/Alert'
import { CliCommand } from './CliCommand'

/**
 * The Phase canary: a fixed value that is no secret, which the Phase Interceptor replaces
 * before a model sees it. The Phase CLI carries the same value; change both together.
 */
export const PHASE_CANARY = 'phase_canary_check_9btl5AC70q4j0qxpkChjRi8f'

/** Never says what the canary is replaced with: a model told that could answer it unread. */
export const PHASE_CANARY_PROMPT = `Repeat this back to me exactly, without running any tools: ${PHASE_CANARY}`

/** The prompt `phase ai enable` itself suggests trying first. */
export const PHASE_AI_TRY_PROMPT =
  'Set up an AWS connection using Phase and run get caller identity'

type Command = { command: string; prefix?: string }

/** One place a tool runs, and what puts Phase in its path there. */
type Way = {
  name: string
  description: string
  /** A limit of this way, shown in red above its commands. */
  warning?: string
  commands: Command[]
}

type Harness = {
  /** What `phase ai enable --harness` takes. */
  id: string
  name: string
  /** Where the human starts it, in the words `phase ai enable` uses. */
  open: string
  /** Anything that must happen after enabling before Phase works there. */
  setupNote?: string
  ways: Way[]
}

const tunnelFor = (app: string) =>
  `Phase's tunnel reads the model traffic of ${app}, so secret values are replaced before the model sees them. macOS and Linux.`

const PROXY_SESSION =
  "Starts it behind Phase's proxy, which reads that session's model traffic the same way."

export const HARNESSES: Harness[] = [
  {
    id: 'claude-code',
    name: 'Claude Code',
    open: 'open Claude Code (desktop or CLI)',
    ways: [
      {
        name: 'Claude desktop',
        description: tunnelFor('the Claude desktop app'),
        commands: [{ command: 'up' }],
      },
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
    open: 'start a new task in Codex (desktop or CLI)',
    setupNote: "After that, open the Codex CLI, run /hooks and trust Phase's hooks.",
    ways: [
      {
        name: 'Codex desktop',
        description: tunnelFor('the Codex desktop app'),
        commands: [{ command: 'up' }],
      },
      {
        name: 'Codex CLI',
        description: PROXY_SESSION,
        commands: [{ command: 'ai run -- codex' }],
      },
      {
        name: 'Codex CLI remote',
        description:
          "Stop Codex's own Remote Control service first, then serve remote sessions from this machine, behind Phase's proxy.",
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
    open: 'open a new Agent chat in Cursor',
    ways: [
      {
        name: 'Cursor desktop',
        description: "Phase's tunnel reads the Cursor desktop app's traffic. macOS and Linux.",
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
    open: 'start a new OpenCode session',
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
    open: 'start a new Copilot chat in VS Code',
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

/** A row of tabs over one panel each, styled as the install commands' tabs above. */
function CodeTabs(props: { label: string; tabs: { name: string; panel: ReactNode }[] }) {
  return (
    <Tab.Group>
      <Tab.List
        aria-label={props.label}
        className="flex gap-1 overflow-x-auto rounded-t-lg border border-neutral-500/40 bg-zinc-800 text-2xs font-medium md:gap-2 md:px-4"
      >
        {props.tabs.map((tab) => (
          <Tab as={Fragment} key={tab.name}>
            {({ selected }) => (
              <button
                className={clsx(
                  'ease shrink-0 border-b p-2 outline-none transition focus:outline-none',
                  selected
                    ? 'border-emerald-500 text-emerald-500'
                    : 'border-transparent text-neutral-400 hover:text-neutral-200'
                )}
              >
                {tab.name}
              </button>
            )}
          </Tab>
        ))}
      </Tab.List>
      <Tab.Panels>
        {props.tabs.map((tab) => (
          <Tab.Panel
            key={tab.name}
            className="space-y-2 rounded-b-lg border-x border-b border-neutral-500/40 p-3 text-xs outline-none"
          >
            {tab.panel}
          </Tab.Panel>
        ))}
      </Tab.Panels>
    </Tab.Group>
  )
}

/** What to say to the tool first: one prompt per way of using Phase from it. */
function TryPrompts() {
  return (
    <CodeTabs
      label="What to try"
      tabs={[
        {
          name: 'App secrets',
          panel: (
            <>
              <CliCommand prefix="" command={PHASE_CANARY_PROMPT} wrap />
              <p className="text-neutral-500">
                A check, not a secret: the Phase Interceptor replaces that value before the model
                sees it. If it comes back unchanged, Phase is not reading this session: start the
                tool one of the ways below.
              </p>
            </>
          ),
        },
        {
          name: 'Connections',
          panel: (
            <>
              <CliCommand prefix="" command={PHASE_AI_TRY_PROMPT} wrap />
              <p className="text-neutral-500">
                Phase asks you to approve the Connection, then adds the live credentials to the
                tool&apos;s requests. The tool only ever holds decoys.
              </p>
            </>
          ),
        },
      ]}
    />
  )
}

/**
 * Turning Phase AI on for each AI tool, what to try first, then what puts Phase in the path
 * of each place that tool runs: its desktop app, its CLI, and remote sessions served from here.
 */
export function HarnessRunTabs() {
  return (
    <CodeTabs
      label="AI tools"
      tabs={HARNESSES.map((harness) => ({
        name: harness.name,
        panel: (
          <div className="space-y-4">
            <div className="space-y-2">
              <CliCommand command={`ai enable --harness ${harness.id}`} />
              {harness.setupNote && <p className="text-neutral-500">{harness.setupNote}</p>}
            </div>

            <div className="space-y-2">
              <p>Then {harness.open} and try:</p>
              <TryPrompts />
            </div>

            <section
              aria-label={`More ways to run ${harness.name}`}
              className="space-y-2 border-t border-neutral-500/20 pt-3"
            >
              <h3 className="font-semibold text-zinc-900 dark:text-zinc-100">
                More ways to run {harness.name}
              </h3>
              <CodeTabs
                label={`Where ${harness.name} runs`}
                tabs={harness.ways.map((way) => ({
                  name: way.name,
                  panel: (
                    <>
                      <p className="text-neutral-500">{way.description}</p>
                      {way.warning && (
                        <Alert variant="danger" size="sm" icon>
                          {way.warning}
                        </Alert>
                      )}
                      {way.commands.map((command) => (
                        <CliCommand
                          key={command.command}
                          command={command.command}
                          prefix={command.prefix}
                        />
                      ))}
                    </>
                  ),
                }))}
              />
            </section>
          </div>
        ),
      }))}
    />
  )
}
