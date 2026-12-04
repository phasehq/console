import {
  agentWordLabel,
  isAgentActive,
  isAgentRequestPending,
  normalizeAgentEnum,
} from '@/components/agents/AgentEnums'

describe('Agent enum helpers', () => {
  test('normalizes GraphQL string enums without depending on casing', () => {
    expect(normalizeAgentEnum(' pending ')).toBe('PENDING')
    expect(normalizeAgentEnum(null)).toBe('')
    expect(isAgentActive('active')).toBe(true)
    expect(isAgentRequestPending('PENDING')).toBe(true)
  })

  test('a word has the spelling listed for it, and no other', () => {
    expect(agentWordLabel('github')).toBe('GitHub')
    expect(agentWordLabel('deploy')).toBe('Deploy')
    // A name every object has is a word like any other.
    expect(agentWordLabel('constructor')).toBe('Constructor')
  })
})
