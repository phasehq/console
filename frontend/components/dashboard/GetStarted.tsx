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
import { GetAgentConnectionIds } from '@/graphql/queries/agents/getAgentConnectionIds.gql'
import { useQuery } from '@apollo/client'
import { AppType, OrganisationType } from '@/apollo/graphql'
import Link from 'next/link'
import { Button } from '../common/Button'
import { CliInstallCommands } from './CliInstallCommands'
import Spinner from '../common/Spinner'
import { CliCommand } from './CliCommand'
import { userHasPermission } from '@/utils/access/permissions'
import { agentsPath } from '@/utils/agents/routes'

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
  const userCanReadConnections = userHasPermission(
    organisation?.role?.permissions,
    'AgentConnections',
    'read'
  )

  const hasPermissionsForGuide =
    userCanReadApps && userCanReadMembers && userCanReadCredentials && userCanReadSyncs
  // The Agent step is shown only to members who can see Agents; its Connection check
  // only to those who can also see Connections.
  const showAgentStep = hasPermissionsForGuide && userCanReadAgents
  const showConnectionCheck = showAgentStep && userCanReadConnections

  const { data, loading: dashboardLoading } = useQuery(GetDashboard, {
    variables: { organisationId: organisation.id },
    skip: !hasPermissionsForGuide,
  })
  // The same query as the sidebar's Agents list, so it is usually already cached.
  const { data: agentsData, loading: agentsLoading } = useQuery(GetAgents, {
    variables: { organisationId: organisation.id },
    skip: !showAgentStep,
  })
  const { data: connectionsData, loading: connectionsLoading } = useQuery(GetAgentConnectionIds, {
    variables: { organisationId: organisation.id },
    skip: !showConnectionCheck,
  })
  const loading = dashboardLoading || agentsLoading || connectionsLoading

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

  const agents: { lastSeenAt?: string | null }[] = agentsData?.agents ?? []
  const agentCreated = agents.length > 0
  const connectionAdded = (connectionsData?.agentConnections?.length ?? 0) > 0
  // An Agent is first seen when a Phase proxy running for it calls Phase.
  const phaseAiOn = agents.some((agent) => Boolean(agent?.lastSeenAt))
  const agentChecks = [agentCreated, ...(showConnectionCheck ? [connectionAdded] : []), phaseAiOn]
  const agentChecksDone = agentChecks.filter(Boolean).length
  const agentSetUp = agentChecksDone === agentChecks.length
  const agentProgress = `${Math.round((agentChecksDone / agentChecks.length) * 100)}%`
  const needsConnection = agentCreated && showConnectionCheck && !connectionAdded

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
    agentCreated ||
    connectionAdded ||
    phaseAiOn ||
    memberInvited ||
    memberAdded ||
    syncAuthAdded ||
    sseEnabled ||
    syncCreated

  // One entry per step shown, true once that step is complete.
  const stepsComplete = [
    appCreated,
    cliSetup,
    ...(showAgentStep ? [agentSetUp] : []),
    memberAdded,
    syncCreated,
  ]
  const stepsDone = stepsComplete.filter(Boolean).length
  const guideProgress = `${Math.round((stepsDone / stepsComplete.length) * 100)}%`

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
            Start using Phase by creating an App and setting up your local dev environment. Give
            your AI tools an Agent so they can use your services without holding the keys, add your
            team members to start collaborating, and set up syncing with third-party services.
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
            title="Create an App"
            defaultOpen={!appCreated}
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
            title="Install and set up the CLI"
            defaultOpen={!cliSetup && guideStarted}
            progress={cliSetup ? '100%' : '0%'}
          >
            <div className="space-y-4">
              <div className="text-xs">
                The Phase CLI is how you can integrate Phase with your local development
                environment.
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
                <div className="my-4">
                  <div className="space-y-3">
                    <div className={clsx('flex items-center gap-2 text-xs', 'text-emerald-500')}>
                      <FaCheckCircle />
                      Install the Phase CLI
                    </div>
                  </div>
                  <div className="space-y-3">
                    <div className={clsx('flex items-center gap-2 text-xs', 'text-emerald-500')}>
                      <FaCheckCircle />
                      Authenticate
                    </div>
                  </div>
                </div>
              )}

              <div className="space-y-3 text-xs">
                <div className="my-4">
                  <div className="space-y-3">
                    <div>3. Link your App</div>
                    <div>
                      <CliCommand command="init" />
                    </div>
                  </div>
                </div>
                <div className="my-4">
                  <div className="space-y-3">
                    <div>4. Start your application and inject secrets</div>
                    <div>
                      <CliCommand
                        command="run <your_start_command>"
                        comment="e.g., phase run yarn start"
                      />
                    </div>
                  </div>
                </div>
                <div className="flex gap-3">
                  <Link href="https://docs.phase.dev/cli/install" target="_blank">
                    <Button variant="secondary">View Docs</Button>
                  </Link>
                </div>
              </div>
            </div>
          </TaskPanel>

          {showAgentStep && (
            <TaskPanel
              title="Set up an AI Agent"
              defaultOpen={!agentSetUp && guideStarted}
              progress={agentProgress}
            >
              <div className="space-y-4">
                <div className="text-xs">
                  An Agent gives an AI tool such as Claude Code or Codex its own identity in Phase.
                  Connect the services it uses, and Phase adds their credentials to its requests, so
                  the tool does not need the keys.
                </div>

                <div className="space-y-2">
                  <ChecklistItem done={agentCreated}>Create an Agent</ChecklistItem>
                  {showConnectionCheck && (
                    <ChecklistItem done={connectionAdded}>
                      Add a Connection for a service it uses
                    </ChecklistItem>
                  )}
                  <ChecklistItem done={phaseAiOn}>
                    Turn on Phase AI where the tool runs
                  </ChecklistItem>
                </div>

                {!phaseAiOn && (
                  <div className="space-y-3 text-xs">
                    <div>
                      On the machine where the AI tool runs, sign in with the Agent&apos;s token,
                      then turn on Phase AI:
                    </div>
                    <CliCommand command="auth --mode token" />
                    <CliCommand command="ai enable" />
                    <div className="text-neutral-500">
                      The token is shown once, when you create the Agent. You can generate another
                      on the Agent&apos;s page.
                    </div>
                  </div>
                )}

                {!agentSetUp && (
                  <div className="flex gap-3">
                    <Link
                      href={agentsPath(organisation.name, needsConnection ? 'connections' : 'all')}
                    >
                      <Button variant="primary">
                        {needsConnection ? 'Go to Connections' : 'Go to Agents'}
                      </Button>
                    </Link>
                  </div>
                )}
              </div>
            </TaskPanel>
          )}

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
