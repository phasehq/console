import { envScope, keptOwn, listNames, plural } from '@/utils/copy'

describe('listNames', () => {
  it('joins names as a sentence would', () => {
    expect(listNames([])).toBe('')
    expect(listNames(['Development'])).toBe('Development')
    expect(listNames(['Development', 'Staging'])).toBe('Development and Staging')
    expect(listNames(['Development', 'Staging', 'Production'])).toBe(
      'Development, Staging and Production'
    )
  })
})

describe('envScope', () => {
  const names = ['Development', 'Staging', 'Production', 'QA']

  it('names a few envs and counts many, saying when others are hidden', () => {
    expect(envScope(names.slice(0, 3))).toBe('Development, Staging and Production')
    expect(envScope(names)).toBe('all 4 environments')
    expect(envScope(names, true)).toBe('the 4 environments shown')
  })
})

describe('keptOwn', () => {
  it('says which hidden envs keep their own, or nothing when none are hidden', () => {
    expect(keptOwn([])).toBe('')
    expect(keptOwn(['QA'])).toBe('QA keeps its own.')
    expect(keptOwn(['QA', 'Demo'])).toBe('QA and Demo keep their own.')
    expect(keptOwn(['QA', 'Demo', 'UAT', 'Perf'])).toBe('The other 4 environments keep their own.')
  })
})

describe('plural', () => {
  it.each([
    [0, '0 members'],
    [1, '1 member'],
    [2, '2 members'],
  ])('counts %i', (count, expected) => {
    expect(plural(count, 'member')).toBe(expected)
  })
})
