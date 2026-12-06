export type HumanCheckEvents = {
  /** A token is ready */
  onToken: (token: string) => void
  /** The token expired; the provider fetches a new one by itself */
  onExpired: () => void
  /** The check failed or timed out; it stays failed until reset */
  onError: () => void
  /** The visitor has to interact, so the widget is about to become visible */
  onInteractive: () => void
}

export type HumanCheckWidget = {
  /** Start over, e.g. after a token was used */
  reset: () => void
  remove: () => void
}

/** What a provider (Turnstile today) implements for <HumanCheck>. */
export type HumanCheckProvider = {
  render: (
    container: HTMLElement,
    options: {
      siteKey: string
      action: string
      theme: 'light' | 'dark'
      events: HumanCheckEvents
    }
  ) => Promise<HumanCheckWidget>
}
