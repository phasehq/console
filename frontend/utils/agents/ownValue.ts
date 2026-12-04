/**
 * The value a record holds under a key, or undefined. A plain object also answers to the
 * names every object inherits, such as `constructor`, so a key that an Agent or the API
 * sent is looked up through here and never with `record[key]`.
 */
export const ownValue = <T>(
  record: Readonly<Record<string, T>> | null | undefined,
  key: string
): T | undefined => (record && Object.hasOwn(record, key) ? record[key] : undefined)
