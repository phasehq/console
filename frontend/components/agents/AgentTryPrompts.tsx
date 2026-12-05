'use client'

import { Tab } from '@headlessui/react'
import clsx from 'clsx'
import Link from 'next/link'
import { Fragment, useState } from 'react'
import { FaCheckCircle, FaTerminal } from 'react-icons/fa'
import CopyButton from '@/components/common/CopyButton'
import { agentCardSurface } from '@/components/agents/AgentUI'
import { AGENT_TRY_PROMPTS, type TryPrompt } from '@/utils/agents/tryPrompts'

/** Text with its `commands` set as code. */
const withCommands = (text: string) =>
  text.split('`').map((part, index) =>
    index % 2 ? (
      <code key={index} className="font-mono text-zinc-900 dark:text-zinc-100">
        {part}
      </code>
    ) : (
      part
    )
  )

/** The frame of a prompt's code box, and the strip its tabs or title sit in. */
export const TRY_PROMPT_BOX = 'overflow-hidden rounded-lg border border-neutral-500/30'
export const TRY_PROMPT_STRIP =
  'flex items-center border-b border-neutral-500/30 bg-zinc-200/70 dark:bg-zinc-800/80'

/** One prompt with its Copy button, then what should happen when it is sent. */
export function TryPromptBody({ item, logsHref }: { item: TryPrompt; logsHref: string }) {
  return (
    <>
      <div className="flex items-start gap-2.5 bg-white/70 py-3.5 pl-4 pr-2 font-mono text-xs leading-6 text-zinc-900 dark:bg-zinc-950/40 dark:text-zinc-100">
        <span aria-hidden="true" className="select-none text-emerald-600 dark:text-emerald-400">
          ›
        </span>
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-words">{item.prompt}</p>
        <div className="-my-1.5 shrink-0 font-sans">
          <CopyButton value={item.prompt} buttonVariant="ghost" title="Copy prompt" />
        </div>
      </div>
      <div className="flex gap-2.5 border-t border-neutral-500/20 px-4 py-3 text-xs leading-5 text-neutral-500">
        <FaCheckCircle
          aria-hidden="true"
          className="mt-0.5 size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400"
        />
        <p>
          <span className="font-medium text-zinc-900 dark:text-zinc-100">What should happen.</span>{' '}
          {withCommands(item.expect)}
          {item.logsLink && (
            <>
              {' '}
              <Link
                href={logsHref}
                className="font-medium text-emerald-700 hover:underline dark:text-emerald-400"
              >
                {item.logsLink}
              </Link>
            </>
          )}
        </p>
      </div>
    </>
  )
}

/**
 * Prompts to paste into an AI tool that has Phase AI on: the canary check first, then one
 * for a Phase app and one for a third-party service. One code box, a tab per prompt.
 */
export function AgentTryPrompts({ logsHref }: { logsHref: string }) {
  const [selected, setSelected] = useState(0)

  return (
    <section aria-label="Try this in your Agent" className={clsx(agentCardSurface(), 'p-4')}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="flex items-center gap-2 text-base font-medium">
          <FaTerminal aria-hidden="true" className="size-4 shrink-0 text-neutral-500" />
          Try this in your Agent
        </h3>
        <p className="text-xs text-neutral-500">
          Paste a prompt into an AI tool that has Phase AI on.
        </p>
      </div>

      <Tab.Group selectedIndex={selected} onChange={setSelected}>
        <div className={clsx(TRY_PROMPT_BOX, 'mt-3')}>
          <div className={TRY_PROMPT_STRIP}>
            {/* No negative margin on a tab: a strip that scrolls sideways would then
                scroll down by that pixel too. */}
            <Tab.List
              aria-label="Prompts"
              className="scrollbar-hide flex min-w-0 overflow-x-auto overflow-y-hidden"
            >
              {AGENT_TRY_PROMPTS.map((item) => (
                <Tab as={Fragment} key={item.name}>
                  {({ selected: active }) => (
                    <button
                      className={clsx(
                        'ease flex shrink-0 items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium outline-none transition focus:outline-none',
                        active
                          ? 'border-emerald-500 text-zinc-900 dark:text-zinc-100'
                          : 'border-transparent text-neutral-500 hover:text-zinc-900 dark:hover:text-zinc-100'
                      )}
                    >
                      {item.name}
                      {item.tag && (
                        <span className="rounded-full bg-emerald-500/15 px-1.5 text-2xs font-medium text-emerald-700 dark:text-emerald-300">
                          {item.tag}
                        </span>
                      )}
                    </button>
                  )}
                </Tab>
              ))}
            </Tab.List>
          </div>

          <Tab.Panels>
            {AGENT_TRY_PROMPTS.map((item) => (
              <Tab.Panel key={item.name} className="outline-none">
                <TryPromptBody item={item} logsHref={logsHref} />
              </Tab.Panel>
            ))}
          </Tab.Panels>
        </div>
      </Tab.Group>
    </section>
  )
}
