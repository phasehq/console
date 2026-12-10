export const colors = [
  '#f4f4f5', //white
  '#71717a', //gray
  '#18181b', //black
  '#ef4444', //red
  '#f97316', //orange
  '#f59e0b', //amber
  '#eab308', //yellow
  '#84cc16', //lime
  '#22c55e', //green
  '#14b8a6', //teal
  '#06b6d4', //cyan
  '#0ea5e9', //sky
  '#3b82f6', //blue
  '#6366f1', //indigo
  '#8b5cf6', //violet
  '#a855f7', //purple
  '#d946ef', //fuchsia
  '#ec4899', //pink
]

/**
 * Converts a camelCase string into a space-separated string.
 * For example, "FooBar" becomes "Foo Bar", and "fooBar" becomes "foo Bar".
 *
 * @param {string} str - The camelCase string to convert.
 * @returns {string} The space-separated string.
 */
export const camelCaseToSpaces = (str: string): string => {
  return str.replace(/([a-z])([A-Z])/g, '$1 $2')
}

/** "Development", "Development and Staging", "Development, Staging and Production" */
export const listNames = (names: string[]) =>
  names.length <= 1 ? names[0] ?? '' : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`

/** The envs a change applies to: named when there are a few, counted when there are many */
export const envScope = (names: string[], othersHidden = false) =>
  names.length <= 3
    ? listNames(names)
    : othersHidden
      ? `the ${names.length} environments shown`
      : `all ${names.length} environments`

/** That the envs not shown keep their own, or nothing when none are hidden */
export const keptOwn = (hiddenNames: string[]) => {
  if (hiddenNames.length === 0) return ''
  if (hiddenNames.length === 1) return `${hiddenNames[0]} keeps its own.`
  const names =
    hiddenNames.length <= 3
      ? listNames(hiddenNames)
      : `The other ${hiddenNames.length} environments`
  return `${names} keep their own.`
}

/**
 * Generates a hex color code from a given string.
 * The same string will always return the same color.
 *
 * @param {string} input - The input string to generate the color from.
 * @returns {string} - A valid hex color code (e.g., #a1b2c3).
 */
export const stringToHexColor = (input: string): string => {
  // Simple hash function to generate a consistent hash from the input string
  let hash = 0
  for (let i = 0; i < input.length; i++) {
    hash = input.charCodeAt(i) + ((hash << 5) - hash)
  }

  // Convert the hash to a hex color code
  let color = '#'
  for (let i = 0; i < 3; i++) {
    const value = (hash >> (i * 8)) & 0xff
    color += ('00' + value.toString(16)).slice(-2)
  }

  return color
}

/**
 * Determines whether to use black or white text on top of a given hex color.
 *
 * @param {string} hexColor - The hex color code (e.g., #a1b2c3).
 * @returns {string} - "black" or "white", depending on the luminance of the background color.
 */
export const getContrastingTextColor = (hexColor: string): string => {
  // Convert hex to RGB
  const r = parseInt(hexColor.slice(1, 3), 16)
  const g = parseInt(hexColor.slice(3, 5), 16)
  const b = parseInt(hexColor.slice(5, 7), 16)

  // Calculate luminance
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255

  // Return black or white depending on luminance
  return luminance > 0.5 ? 'black' : 'white'
}

/**
 * Generates a random hexadecimal color string.
 *
 * @returns {string} A string representing a random hex color in the format "#RRGGBB".
 */
export const generateRandomHexColor = (): string => {
  // Generate a random number between 0 and 0xFFFFFF, then convert to a hexadecimal string
  const randomColor = Math.floor(Math.random() * 0xffffff).toString(16)
  // Pad the string with leading zeros if necessary to ensure it has a length of 6 characters
  return '#' + randomColor.padStart(6, '0')
}

/**
 * Returns a random color from a curated list of colors.
 *
 * @returns {string} A random color in hex format.
 */
export const getRandomCuratedColor = (): string => {
  const randomIndex = Math.floor(Math.random() * colors.length)
  return colors[randomIndex]
}

/**
 * Checks if a string contains at least one non-space character
 *
 * @param {string} value
 * @returns {boolean}
 */
export const stringContainsCharacters = (value: string) => {
  const trimmedValue = value.trim() // Trim leading and trailing spaces
  const isValid = /^(?!\s*$).+/.test(trimmedValue) // Validate using the regex

  return isValid
}

/**
 * Regex to check if a string is a valid UUID
 *
 * @param {string} value
 * @returns {boolean}
 */
export const isUUID = (value: string) =>
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)

/**
 * Generates a random alphanumeric string of specified length.
 * @param {number} min Minimum length of the string (default is 6)
 * @param {number} max Maximum length of the string (default is 18)
 * @returns {string} A random string
 */
export const randomString = (min = 6, max = 18) => {
  const length = Math.floor(Math.random() * (max - min + 1)) + min
  const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
  let result = ''
  for (let i = 0; i < length; i++) {
    result += chars.charAt(Math.floor(Math.random() * chars.length))
  }
  return result
}

export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`
