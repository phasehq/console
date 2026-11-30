import { Tab } from '@headlessui/react'
import clsx from 'clsx'
import { Fragment, ReactNode } from 'react'
import { CliCommand } from './CliCommand'

/** The prompt `phase ai enable` itself suggests trying first. */
export const PHASE_AI_TRY_PROMPT =
  'Set up an AWS connection using Phase and run get caller identity'

type Command = { command: string; prefix?: string }

type Harness = {
  /** What `phase ai enable --harness` takes. */
  id: string
  name: string
  /** Where the human starts it, in the words `phase ai enable` uses. */
  open: string
  /** Anything that must happen after enabling before Phase works there. */
  setupNote?: string
  /** The command `phase ai run` starts, for tools started from a terminal. */
  run?: string
  remote?: { description: string; commands: Command[] }
}

export const HARNESSES: Harness[] = [
  {
    id: 'claude-code',
    name: 'Claude Code',
    open: 'open Claude Code (desktop or CLI)',
    run: 'claude',
    remote: {
      description:
        "Sessions you start from claude.ai/code or the Claude app run on this machine, behind Phase's proxy.",
      commands: [{ command: 'ai run -- claude remote-control' }],
    },
  },
  {
    id: 'codex',
    name: 'Codex',
    open: 'start a new task in Codex (desktop or CLI)',
    setupNote: "After that, open the Codex CLI, run /hooks and trust Phase's hooks.",
    run: 'codex',
    remote: {
      description:
        "Stop Codex's own Remote Control service first, then serve remote sessions from this machine, behind Phase's proxy.",
      commands: [
        { prefix: 'codex', command: 'remote-control stop' },
        { command: 'ai run -- codex remote-control --no-daemon' },
      ],
    },
  },
  {
    id: 'cursor',
    name: 'Cursor',
    open: 'open a new Agent chat in Cursor',
  },
  {
    id: 'opencode',
    name: 'OpenCode',
    open: 'start a new OpenCode session',
    run: 'opencode',
  },
  {
    id: 'copilot',
    name: 'VS Code Copilot',
    open: 'start a new Copilot chat in VS Code',
    setupNote:
      "Copilot gets Phase's skill but not the automatic proxy: use Whole machine, below, to send its commands through Phase.",
  },
]

/** One way to run a tool: what it does, then the commands. */
function RunOption(props: { title: string; description: string; commands: Command[] }) {
  return (
    <div className="space-y-1.5">
      <p>
        <span className="font-medium text-zinc-900 dark:text-zinc-100">{props.title}.</span>{' '}
        <span className="text-neutral-500">{props.description}</span>
      </p>
      {props.commands.map((command) => (
        <CliCommand key={command.command} command={command.command} prefix={command.prefix} />
      ))}
    </div>
  )
}

/**
 * Turning Phase AI on for each AI tool, then the other ways to run it: the whole machine
 * through Phase's tunnel, one session through its proxy, or remote sessions served from here.
 */
export function HarnessRunTabs(props: { workflowId?: string; workflowNote?: ReactNode }) {
  const workflowFlag = props.workflowId ? ` --workflow ${props.workflowId}` : ''

  return (
    <Tab.Group>
      {/* Styled as the install commands' tabs above it. */}
      <Tab.List
        aria-label="AI tools"
        className="flex gap-1 overflow-x-auto rounded-t-lg border border-neutral-500/40 bg-zinc-800 text-2xs font-medium md:gap-2 md:px-4"
      >
        {HARNESSES.map((harness) => (
          <Tab as={Fragment} key={harness.id}>
            {({ selected }) => (
              <button
                className={clsx(
                  'ease shrink-0 border-b p-2 outline-none transition focus:outline-none',
                  selected
                    ? 'border-emerald-500 text-emerald-500'
                    : 'border-transparent text-neutral-400 hover:text-neutral-200'
                )}
              >
                {harness.name}
              </button>
            )}
          </Tab>
        ))}
      </Tab.List>
      <Tab.Panels>
        {HARNESSES.map((harness) => (
          <Tab.Panel
            key={harness.id}
            className="space-y-4 rounded-b-lg border-x border-b border-neutral-500/40 p-3 text-xs outline-none"
          >
            <div className="space-y-2">
              <CliCommand command={`ai enable --harness ${harness.id}${workflowFlag}`} />
              {props.workflowNote}
              {harness.setupNote && <p className="text-neutral-500">{harness.setupNote}</p>}
            </div>

            <div className="space-y-2">
              <p>Then {harness.open} and say:</p>
              <CliCommand prefix="" command={PHASE_AI_TRY_PROMPT} wrap />
            </div>

            <section
              aria-label={`More ways to run ${harness.name}`}
              className="space-y-3 border-t border-neutral-500/20 pt-3"
            >
              <h3 className="font-semibold text-zinc-900 dark:text-zinc-100">
                More ways to run {harness.name}
              </h3>
              <RunOption
                title="Whole machine"
                description="Phase's tunnel also reads the model's traffic, desktop apps included, so secret values are masked before the model sees them. macOS and Linux."
                commands={[{ command: 'up' }]}
              />
              {harness.run && (
                <RunOption
                  title="One session"
                  description="Starts it behind Phase's proxy, which reads that session's model traffic the same way."
                  commands={[{ command: `ai run -- ${harness.run}` }]}
                />
              )}
              {harness.remote && (
                <RunOption
                  title="Remote Control"
                  description={harness.remote.description}
                  commands={harness.remote.commands}
                />
              )}
            </section>
          </Tab.Panel>
        ))}
      </Tab.Panels>
    </Tab.Group>
  )
}
