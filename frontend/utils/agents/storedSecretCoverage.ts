/**
 * What the Phase Interceptor always looks for, as the Phase CLI indexes it (`pkg/censor/entries.go`,
 * `internal/leakguard` and the Phase token rules of `pkg/censor/rules.yaml`). Change both together.
 */
export const STORED_SECRET_COVERAGE: { label: string; badges?: string[]; text?: string }[] = [
  { label: 'Secret types', badges: ['Secret', 'Sealed', 'Dynamic'] },
  {
    label: 'Phase tokens',
    badges: ['Personal access token', 'Service account token', 'Agent token'],
  },
  { label: 'Value length', text: '12 characters or more, up to 64 KB.' },
  {
    label: 'Found as',
    text: 'The value as stored, or written in Base64, hex, URL encoding or a JSON string.',
  },
  {
    label: 'Not replaced',
    text: 'Config values, values shorter than 12 characters, values made of only a few different characters, such as one character repeated, and secrets the Phase CLI has not fetched on that machine.',
  },
]
