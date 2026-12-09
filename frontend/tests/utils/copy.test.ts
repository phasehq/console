import { plural } from '@/utils/copy'

describe('plural', () => {
  it.each([
    [0, '0 members'],
    [1, '1 member'],
    [2, '2 members'],
  ])('counts %i', (count, expected) => {
    expect(plural(count, 'member')).toBe(expected)
  })
})
