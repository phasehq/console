import React, { act } from 'react'
import { createRoot, Root } from 'react-dom/client'
import { EnvironmentType, SecretType } from '@/apollo/graphql'
import { EnvPresence } from '@/app/[team]/apps/[app]/_components/EnvPresence'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = (id: string, name: string, color = '#22c55e') =>
  ({ id, name, color }) as Partial<EnvironmentType>
const secret = { id: 's', key: 'API_KEY', value: 'v' } as SecretType

describe('EnvPresence', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  const render = (pending: string[] = []) =>
    act(() =>
      root.render(
        <EnvPresence
          envs={[
            { env: env('dev', 'Development'), secret },
            { env: env('stg', 'Staging', '#eab308'), secret: null },
            { env: env('prd', 'Production', '#ef4444'), secret },
          ]}
          pendingEnvIds={new Set(pending)}
        />
      )
    )
  const dots = () => Array.from(container.querySelectorAll<HTMLSpanElement>('[role=img] > span'))

  it('names the envs with a value and those without', () => {
    render()
    expect(container.querySelector('[role=img]')!.getAttribute('aria-label')).toBe(
      'In Development, Production; missing in Staging'
    )
  })

  it('fills a dot in its env colour, and rings one with no value', () => {
    render()
    const [dev, stg, prd] = dots()
    expect(dev.style.backgroundColor).toBe('rgb(34, 197, 94)')
    expect(prd.style.backgroundColor).toBe('rgb(239, 68, 68)')
    expect(stg.style.backgroundColor).toBe('')
    expect(stg.className).toContain('border')
  })

  it('shows an env still decrypting as neither, and leaves it out of the label', () => {
    render(['stg'])
    const stg = dots()[1]
    expect(stg.style.backgroundColor).toBe('')
    expect(stg.className).not.toContain('border')
    expect(container.querySelector('[role=img]')!.getAttribute('aria-label')).toBe(
      'In Development, Production'
    )
  })
})
