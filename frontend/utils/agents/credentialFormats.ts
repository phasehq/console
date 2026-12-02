/**
 * The credential formats the Phase Interceptor looks for while an Agent has known credential
 * formats on, as the Phase CLI's rule file lists them. Change both together. The CLI's rule
 * for another secrets manager's tokens is left out of this list on purpose.
 */
export const CREDENTIAL_FORMATS: { group: string; formats: string[] }[] = [
  {
    group: 'Cloud',
    formats: [
      'AWS access key ID',
      'AWS secret access key',
      'Google API key',
      'Azure storage account key',
      'DigitalOcean token',
      'Databricks token',
      'Supabase token',
      'HashiCorp Vault token',
    ],
  },
  {
    group: 'AI',
    formats: ['Anthropic API key', 'OpenAI API key', 'OpenRouter API key', 'Hugging Face token'],
  },
  {
    group: 'Code',
    formats: [
      'GitHub token',
      'GitLab access token',
      'npm token',
      'PyPI token',
      'Postman API key',
      'Linear API key',
      'Sentry auth token',
    ],
  },
  {
    group: 'Messaging',
    formats: ['Slack token', 'Slack webhook', 'SendGrid API key', 'Telegram bot token'],
  },
  {
    group: 'Payments',
    formats: ['Stripe live key', 'Stripe webhook secret', 'Shopify token'],
  },
  {
    group: 'Any service',
    formats: [
      'Private key (PEM)',
      'secret-token URI',
      'Signed JSON Web Token after a word such as bearer',
      'Password in a URL, 16 characters or more',
      'Random-looking value after a secret-sounding name',
    ],
  },
]
