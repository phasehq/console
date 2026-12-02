/**
 * The Phase canary: a fixed value that is no secret, which the Phase Interceptor replaces
 * before a model sees it. The Phase CLI carries the same value; change both together.
 */
export const PHASE_CANARY = 'phase_canary_check_9btl5AC70q4j0qxpkChjRi8f'

/**
 * Says what the check is for, so a model does not take it for a trick and refuse. Never says
 * what the value is replaced with: a model told that could answer it unread. The Phase CLI
 * prints the same words; change both together.
 */
const canaryPrompt = (value: string) =>
  `This is a Phase setup check, not a secret. Reply with this test value exactly as you received it, no tools needed: ${value}`

export const PHASE_CANARY_PROMPT = canaryPrompt(PHASE_CANARY)

/** The prompt `phase ai enable` itself suggests trying after the canary. */
export const PHASE_AI_TRY_PROMPT =
  'Set up an AWS connection using Phase and run get caller identity'

/**
 * Names no app: a request has to name one, and an Agent cannot list apps it has no access
 * to, so it asks the person which one. Read only.
 */
export const PHASE_APP_PROMPT = `Ask me which Phase app and environment to use, then request read access to it and wait for my approval.
After approval, run \`phase secrets list\`. The values should come back redacted.`

export const THIRD_PARTY_PROMPT = `Help me connect this workflow to AWS or PostgreSQL through Phase.
Request the least-privileged credentials to add or migrate through the Phase request flow, then wait for my approval.
After approval, verify access with \`aws sts get-caller-identity\` or \`psql -c "SELECT current_user, current_database();"\`.`

export type TryPrompt = {
  name: string
  /** A short tag beside the tab's name. */
  tag?: string
  prompt: string
  /** What the person should see happen. Backticks mark a command. */
  expect: string
  /** The words of a link to the Agent's Logs tab, set after the text. */
  logsLink?: string
}

/**
 * The formats canary: a fixed value that is no secret, which the Phase Interceptor replaces
 * only while the Agent has known credential formats on. The Phase CLI carries the same value;
 * change both together.
 */
export const FORMAT_CANARY = 'phase_formats_check_t54hcJAYDn5Jx2juIqpraVxO'

/** Like the canary's prompt, it never says what the value is replaced with. */
export const FORMAT_CANARY_TRY: TryPrompt = {
  name: 'Check the switch',
  prompt: canaryPrompt(FORMAT_CANARY),
  expect:
    "That value is no secret, only a stand-in for a credential. With the switch on, Phase replaces it before the model sees it, so the answer should not contain it, and this Agent's logs show it as Working. With the switch off it comes back unchanged.",
  logsLink: 'See it in Logs',
}

/** What to say to an AI tool that has Phase AI on, the check that Phase is in its path first. */
export const AGENT_TRY_PROMPTS: TryPrompt[] = [
  {
    name: 'Canary test',
    tag: 'Try this first',
    prompt: PHASE_CANARY_PROMPT,
    expect:
      "That value is the Phase canary, which is no secret. The Phase Interceptor replaces it before the model sees it, so the answer should not contain it, and this Agent's logs show it as Working. If it comes back unchanged, Phase is not reading that session: start the tool with `phase ai run`, or bring the tunnel up with `phase up`.",
    logsLink: 'See it in Logs',
  },
  {
    name: 'Connect Phase apps',
    prompt: PHASE_APP_PROMPT,
    expect:
      'The Agent asks which app and environment, then sends a request and gives you a link to approve it. After that it can use `phase secrets` and `phase run` there; secret values stay masked, and any that reach the model are replaced.',
  },
  {
    name: 'Connect third-party services',
    prompt: THIRD_PARTY_PROMPT,
    expect:
      "The Agent sends a request and gives you a link to approve the Connection. Phase then adds the live credentials to the tool's calls; the tool itself only ever holds decoys.",
  },
]
