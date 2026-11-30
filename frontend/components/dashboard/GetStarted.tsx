import { Disclosure, Transition } from '@headlessui/react'
import clsx from 'clsx'
import { ReactNode, useEffect, useState } from 'react'
import {
  FaCheckCircle,
  FaChevronRight,
  FaMinusCircle,
  FaPlusCircle,
  FaRegCircle,
  FaRegDotCircle,
} from 'react-icons/fa'
import { GetDashboard } from '@/graphql/queries/getDashboard.gql'
import { GetAgents } from '@/graphql/queries/agents/getAgents.gql'
import { useQuery } from '@apollo/client'
import { AppType, OrganisationType } from '@/apollo/graphql'
import Link from 'next/link'
import { Button } from '../common/Button'
import { CliInstallCommands } from './CliInstallCommands'
import Spinner from '../common/Spinner'
import { CliCommand } from './CliCommand'
import { HarnessRunTabs } from './HarnessRunTabs'
import { userHasPermission } from '@/utils/access/permissions'
import { agentsPath } from '@/utils/agents/routes'
import { isAgentActive } from '@/components/agents/AgentEnums'

/** Not started, partly done (amber) or done (green). */
const ProgressIcon = (props: { progress: string }) =>
  props.progress === '100%' ? (
    <FaCheckCircle className="text-emerald-500" />
  ) : props.progress === '0%' ? (
    <FaRegCircle className="text-neutral-500" />
  ) : (
    <FaRegDotCircle className="text-amber-500" />
  )

/* Deliberately minimal paint — two solid rects, no radius/clip/shadow/
   transform on the bar itself (the card root's overflow-hidden rounds it).
   Fancier variants (scaleX fill, rounded inset ring) mis-rasterized in
   Firefox as a partially thinner bar. */
const ProgressBar = (props: { progress: string }) => (
  <div className="h-0.5 w-full bg-neutral-300 dark:bg-neutral-600">
    <div
      className={clsx(
        'h-full transition-all ease',
        props.progress === '100%' ? 'bg-emerald-500' : 'bg-amber-500'
      )}
      style={{ width: props.progress }}
    ></div>
  </div>
)

const TaskPanel = (props: {
  title: string
  progress: string
  defaultOpen: boolean
  children: ReactNode
}) => {
  const { title, progress, defaultOpen, children } = props

  return (
    <Disclosure
      as="div"
      defaultOpen={defaultOpen}
      // real border, not ring-inset: an inset box-shadow spanning the card is the
      // classic WebRender tile-seam trigger on thin edges (visually identical)
      className="border border-neutral-500/40 rounded-md overflow-hidden flex flex-col divide-y divide-neutral-500/30 w-full text-xs"
    >
      {({ open }) => (
        <>
          <Disclosure.Button>
            <div>
              <div
                className={clsx(
                  'p-3 flex justify-between items-center gap-6 transition ease w-full',
                  open
                    ? 'bg-zinc-200 dark:bg-zinc-800 rounded-t-md'
                    : 'bg-zinc-300 hover:bg-zinc-200 dark:bg-zinc-900 dark:hover:bg-zinc-800 rounded-md'
                )}
              >
                <div className="flex items-center gap-2">
                  <ProgressIcon progress={progress} />
                  <h2 className="text-xs font-semibold text-black dark:text-white">{title}</h2>
                </div>
                <FaChevronRight
                  className={clsx(
                    'transform transition ease text-neutral-500',
                    open ? 'rotate-90' : 'rotate-0'
                  )}
                />
              </div>
              <ProgressBar progress={progress} />
            </div>
          </Disclosure.Button>

          <Transition
            enter="transition duration-100 ease-out"
            enterFrom="transform scale-95 opacity-0"
            enterTo="transform scale-100 opacity-100"
            leave="transition duration-75 ease-out"
            leaveFrom="transform scale-100 opacity-100"
            leaveTo="transform scale-95 opacity-0"
          >
            <Disclosure.Panel>
              <div className="p-3">{children}</div>
            </Disclosure.Panel>
          </Transition>
        </>
      )}
    </Disclosure>
  )
}

/** One thing a step asks for, ticked once it is done. */
const ChecklistItem = (props: { done: boolean; children: ReactNode }) => (
  <div
    className={clsx(
      'flex items-center gap-2 text-xs',
      props.done ? 'text-emerald-500' : 'text-neutral-500'
    )}
  >
    {props.done ? <FaCheckCircle aria-hidden="true" /> : <FaRegCircle aria-hidden="true" />}
    <span className="sr-only">{props.done ? 'Done: ' : 'To do: '}</span>
    {props.children}
  </div>
)

type GuideAgent = {
  name: string
  status?: string | null
  lastSeenAt?: string | null
  createdAt?: string | null
  viewerWorkflowIds?: string[] | null
  workflows?: { id: string; name: string; createdAt?: string | null }[] | null
}

const timeOf = (value?: string | null) => (value ? new Date(value).getTime() : 0)

/**
 * The Workflow `phase ai enable` names for a personal login, which Phase AI needs one of: the
 * oldest Workflow the viewer may run (an Agent is created with one) of the active Agent seen,
 * or else made, most recently.
 */
const workflowForCli = (agents: GuideAgent[]) => {
  const ordered = agents
    .filter((agent) => isAgentActive(agent.status))
    .sort(
      (left, right) =>
        timeOf(right.lastSeenAt) - timeOf(left.lastSeenAt) ||
        timeOf(right.createdAt) - timeOf(left.createdAt)
    )
  for (const agent of ordered) {
    const runnable = new Set(agent.viewerWorkflowIds ?? [])
    const [workflow] = (agent.workflows ?? [])
      .filter((candidate) => runnable.has(candidate.id))
      .sort((left, right) => timeOf(left.createdAt) - timeOf(right.createdAt))
    if (workflow) return { id: workflow.id, name: workflow.name, agentName: agent.name }
  }
  return null
}

export const GetStarted = (props: { organisation: OrganisationType }) => {
  const { organisation } = props

  // Permissions
  const userCanReadApps = userHasPermission(organisation?.role?.permissions, 'Apps', 'read')
  const userCanReadMembers = userHasPermission(organisation?.role?.permissions, 'Members', 'read')
  const userCanReadCredentials = userHasPermission(
    organisation?.role?.permissions,
    'IntegrationCredentials',
    'read'
  )
  const userCanReadSyncs = userHasPermission(
    organisation?.role?.permissions,
    'Integrations',
    'read',
    true
  )
  const userCanReadAgents = userHasPermission(organisation?.role?.permissions, 'Agents', 'read')

  const hasPermissionsForGuide =
    userCanReadApps && userCanReadMembers && userCanReadCredentials && userCanReadSyncs
  // Agents tell whether Phase AI has run, and which Workflow the CLI's commands name.
  const canSeeAgents = hasPermissionsForGuide && userCanReadAgents

  const { data, loading: dashboardLoading } = useQuery(GetDashboard, {
    variables: { organisationId: organisation.id },
    skip: !hasPermissionsForGuide,
  })
  // The same query as the sidebar's Agents list, so it is usually already cached.
  const { data: agentsData, loading: agentsLoading } = useQuery(GetAgents, {
    variables: { organisationId: organisation.id },
    skip: !canSeeAgents,
  })
  const loading = dashboardLoading || agentsLoading

  const [showGuide, setShowGuide] = useState(true)

  useEffect(() => {
    const hideGuide = localStorage.getItem('hideGettingStartedGuide')
    if (hideGuide === 'true') {
      setShowGuide(false)
    }
  }, [])

  const clearLocalStorageKey = () => {
    localStorage.removeItem('hideGettingStartedGuide')
  }

  const handleShowGuide = () => {
    setShowGuide(true)
    clearLocalStorageKey()
  }
  // Don't count the example app setup during on-boarding
  const userApps = data?.apps.filter((app: AppType) => app.name !== 'example-app')
  const appCreated = userApps?.length > 0

  const cliSetup = data?.userTokens.length > 0

  const agents: GuideAgent[] = (agentsData?.agents ?? []).filter(Boolean)
  // An Agent is first seen when a Phase proxy running for it calls Phase.
  const phaseAiOn = agents.some((agent) => Boolean(agent.lastSeenAt))
  const cliWorkflow = workflowForCli(agents)
  // The CLI step is done once the CLI is signed in and, where Agents can be seen, Phase AI has run.
  const cliChecks = [cliSetup, ...(canSeeAgents ? [phaseAiOn] : [])]
  const cliDone = cliChecks.every(Boolean)
  const cliProgress = `${Math.round((cliChecks.filter(Boolean).length / cliChecks.length) * 100)}%`

  const memberInvited = data?.organisationInvites.length > 0
  const memberAdded = data?.organisationMembers.length > 1
  const membersProgress = memberAdded ? '100%' : memberInvited ? '50%' : '0%'

  const syncAuthAdded = data?.savedCredentials.length > 0
  const sseEnabled: boolean = data?.apps.some((app: AppType) => app.sseEnabled)
  const syncCreated = data?.syncs.length > 0
  const integrationProgress = syncCreated
    ? '100%'
    : sseEnabled
      ? '66%'
      : syncAuthAdded
        ? '33%'
        : '0%'

  const guideStarted: boolean =
    appCreated ||
    cliSetup ||
    agents.length > 0 ||
    phaseAiOn ||
    memberInvited ||
    memberAdded ||
    syncAuthAdded ||
    sseEnabled ||
    syncCreated

  // One entry per step shown, true once that step is complete.
  const stepsComplete = [cliDone, appCreated, memberAdded, syncCreated]
  const stepsDone = stepsComplete.filter(Boolean).length
  const guideProgress = `${Math.round((stepsDone / stepsComplete.length) * 100)}%`

  // A personal login runs Phase AI for one of an Agent's Workflows, so the command names one.
  const workflowNote = cliWorkflow ? (
    <p className="text-neutral-500">
      Runs as you, for the {cliWorkflow.name} Workflow of {cliWorkflow.agentName}.
    </p>
  ) : canSeeAgents ? (
    <p className="text-neutral-500">
      Phase AI runs as you for one of an Agent&apos;s Workflows.{' '}
      <Link
        href={agentsPath(organisation.name, 'all')}
        className="font-medium text-emerald-600 hover:underline dark:text-emerald-400"
      >
        Create an Agent
      </Link>{' '}
      and its Workflow fills in here.
    </p>
  ) : null

  // Hidden until shown again: the choice is kept in this browser under the same key as before.
  const HideGuideButton = () => {
    const handleHideGuide = () => {
      localStorage.setItem('hideGettingStartedGuide', 'true')
      setShowGuide(false)
    }

    return (
      <Button variant="secondary" onClick={handleHideGuide}>
        <FaMinusCircle /> Hide guide
      </Button>
    )
  }

  if (!hasPermissionsForGuide) return <></>

  // A hidden guide folds into one line, like a closed step, with the progress of them all.
  if (!showGuide)
    return (
      <section
        aria-label="Getting started"
        className="border border-neutral-500/40 rounded-md overflow-hidden w-full text-xs"
      >
        <div className="p-3 flex items-center justify-between gap-4 bg-zinc-300 dark:bg-zinc-900">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <ProgressIcon progress={loading ? '0%' : guideProgress} />
            <h2 className="text-xs font-semibold text-black dark:text-white">Getting started</h2>
            {!loading && (
              <span className="text-neutral-500">
                <span aria-hidden="true">· </span>
                {stepsDone} of {stepsComplete.length} steps done
              </span>
            )}
          </div>
          {/* Never squeezed: a squeezed button cuts its label off. */}
          <span className="shrink-0">
            <Button onClick={handleShowGuide} variant="secondary">
              <FaPlusCircle /> Show guide
            </Button>
          </span>
        </div>
        <ProgressBar progress={loading ? '0%' : guideProgress} />
      </section>
    )

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-black dark:text-white font-semibold text-base">Getting started</h1>
          <p className="text-neutral-500 text-xs">
            Start by installing the Phase CLI and turning on Phase AI, so your AI tools can use your
            services without holding the keys. Then create an App for your secrets, add your team
            members to start collaborating, and set up syncing with third-party services.
          </p>
        </div>
        {/* Never squeezed: a squeezed button cuts its label off. */}
        <span className="shrink-0">
          <HideGuideButton />
        </span>
      </div>

      {loading ? (
        <div className="p-20 flex items-center justify-center">
          <Spinner size="lg" />
        </div>
      ) : (
        <div className="space-y-4">
          <TaskPanel
            title="Install and set up the CLI"
            defaultOpen={!cliDone}
            progress={cliProgress}
          >
            <div className="space-y-4">
              <div className="text-xs">
                The Phase CLI brings Phase to your machine. With Phase AI turned on, your AI tools
                reach your services through Phase, without holding the keys.
              </div>

              {/* Show as plain text step before completion */}
              {!cliSetup && (
                <>
                  <div>
                    <div className="my-4 text-xs">1. Install the Phase CLI</div>
                    <CliInstallCommands />
                  </div>
                  <div className="space-y-3 text-xs">
                    <div>2. Authenticate</div>
                    <div>
                      <CliCommand command="auth" />
                    </div>
                  </div>
                </>
              )}

              {/* Show as a completed step after completion */}
              {cliSetup && (
                <div className="my-4 space-y-2">
                  <ChecklistItem done>Install the Phase CLI</ChecklistItem>
                  <ChecklistItem done>Authenticate</ChecklistItem>
                </div>
              )}

              <div className="space-y-3 text-xs">
                <div>3. Turn on Phase AI for your AI tool</div>
                <HarnessRunTabs workflowId={cliWorkflow?.id} workflowNote={workflowNote} />
              </div>

              <div className="flex gap-3">
                <Link href="https://docs.phase.dev/cli/install" target="_blank">
                  <Button variant="secondary">View Docs</Button>
                </Link>
              </div>
            </div>
          </TaskPanel>

          <TaskPanel
            title="Create an App"
            defaultOpen={!appCreated && guideStarted}
            progress={appCreated ? '100%' : '0%'}
          >
            <div className="space-y-4">
              <div className="text-xs">
                Apps are where you can store, manage and sync secrets across{' '}
                <code className="bg-neutral-500/40 rounded-full py-0.5 px-2">Development</code>{' '}
                <code className="bg-neutral-500/40 rounded-full py-0.5 px-2">Staging</code> and{' '}
                <code className="bg-neutral-500/40 rounded-full py-0.5 px-2">Production</code>{' '}
                environments.
              </div>
              <ChecklistItem done={appCreated}>Create a new App</ChecklistItem>
              {!appCreated && (
                <div className="flex gap-3">
                  <Link href={`/${organisation.name}/apps`}>
                    <Button variant="primary">Go to Apps</Button>
                  </Link>
                  <Link href="https://docs.phase.dev/console/apps" target="_blank">
                    <Button variant="secondary">View Docs</Button>
                  </Link>
                </div>
              )}
            </div>
          </TaskPanel>

          <TaskPanel
            title="Add an Organisation member"
            defaultOpen={!memberAdded && guideStarted}
            progress={membersProgress}
          >
            <div className="space-y-4">
              <ul className="list-disc list-inside text-xs">
                <li>Invite team members to collaborate with you and securely share secrets.</li>
                <li>
                  Team members need to accept your invite and join the Organisation before they can
                  be added to specific Apps to get access to Secrets.
                </li>
                <li>
                  Team members can be given a role based on the actions and resources they require.
                </li>
              </ul>

              <div className="space-y-2">
                <ChecklistItem done={memberInvited}>Invite a team member</ChecklistItem>
                <ChecklistItem done={memberAdded}>Member joined Organisation</ChecklistItem>
              </div>

              {!memberAdded && (
                <div className="flex gap-3">
                  <Link href={`/${organisation.name}/access/members`}>
                    <Button variant="primary">Go to Members</Button>
                  </Link>
                  <Link
                    href="https://docs.phase.dev/console/users#add-users-to-an-organisation"
                    target="_blank"
                  >
                    <Button variant="secondary">View Docs</Button>
                  </Link>
                </div>
              )}
            </div>
          </TaskPanel>

          <TaskPanel
            title="Set up an integration"
            defaultOpen={!syncCreated && guideStarted}
            progress={integrationProgress}
          >
            <div className="space-y-4">
              <ul className="list-disc list-inside text-xs">
                <li>
                  Integrations sync your secrets from a specific Environment to third-party
                  services.
                </li>
                <li>To get started with Integrations, you need to:</li>
              </ul>

              <div className="space-y-2">
                <ChecklistItem done={syncAuthAdded}>
                  Add third-party service credentials
                </ChecklistItem>
                <ChecklistItem done={sseEnabled}>Enable syncing for an App</ChecklistItem>
                <ChecklistItem done={syncCreated}>Set up a Sync</ChecklistItem>
              </div>

              <div className="flex gap-3">
                <Link href={`/${organisation.name}/integrations`}>
                  <Button variant="primary">Go to Integrations</Button>
                </Link>
                <Link href="https://docs.phase.dev/integrations/platforms/docker" target="_blank">
                  <Button variant="secondary">View Docs</Button>
                </Link>
              </div>
            </div>
          </TaskPanel>
        </div>
      )}
    </div>
  )
}
