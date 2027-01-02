import { describe, expect, it } from 'vitest'
import { togglePoolGroup, canTogglePoolGroup } from './ceoModelPool'

describe('CEO explicit account snapshot', () => {
  it('selects and clears the complete current list without adding unselected accounts', () => {
    const selected = togglePoolGroup(['2:1'], ['1:1','1:2'])
    expect(selected).toEqual(['2:1','1:1','1:2'])
    expect(togglePoolGroup(selected, ['1:1','1:2'])).toEqual(['2:1'])
    expect(selected).not.toContain('1:3')
  })
  it('refuses partial selection when the explicit authorization limit would be exceeded', () => {
    expect(canTogglePoolGroup(['1:1'], ['2:1','2:2'], 2)).toBe(false)
    expect(togglePoolGroup(['1:1'], ['2:1','2:2'], 2)).toEqual(['1:1'])
  })
})
