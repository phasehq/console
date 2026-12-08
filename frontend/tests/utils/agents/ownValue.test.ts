import { ownValue } from '@/utils/agents/ownValue'

describe("a record's own value", () => {
  const names: Record<string, string> = { github: 'GitHub' }

  test('is the value the record itself holds', () => {
    expect(ownValue(names, 'github')).toBe('GitHub')
    expect(ownValue(names, 'gitlab')).toBeUndefined()
  })

  test.each(['constructor', 'toString', 'valueOf', 'hasOwnProperty', '__proto__'])(
    'is never what every object inherits: %s',
    (key) => {
      expect(ownValue(names, key)).toBeUndefined()
    }
  )

  test('is a value stored under such a name', () => {
    expect(ownValue({ constructor: 'entered' }, 'constructor')).toBe('entered')
    expect(ownValue(JSON.parse('{"__proto__":"entered"}'), '__proto__')).toBe('entered')
  })

  test('is undefined without a record', () => {
    expect(ownValue(undefined, 'github')).toBeUndefined()
    expect(ownValue(null, 'github')).toBeUndefined()
  })
})
