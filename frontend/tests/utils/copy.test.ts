import { listNames } from '@/utils/copy'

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
