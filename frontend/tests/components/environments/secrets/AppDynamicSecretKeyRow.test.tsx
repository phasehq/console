import { act } from 'react'
import { createRoot } from 'react-dom/client'

import { DynamicSecretType, EnvironmentType } from '@/apollo/graphql'
import { AppDynamicSecretKeyRow } from '@/app/[team]/apps/[app]/_components/AppDynamicSecretKeyRow'
;(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true

const env = (id: string, name: string) => ({ id, name }) as EnvironmentType
const dynamicSecret = (...names: string[]) =>
  ({ keyMap: names.map((keyName) => ({ id: keyName, keyName })) }) as unknown as DynamicSecretType

const dev = env('dev', 'Development')
const staging = env('staging', 'Staging')
const prod = env('prod', 'Production')
const qa = env('qa', 'QA')
// QA is shown but still decrypting; it maps the key
const columns = [dev, staging, prod].map((e) => ({ env: e, checked: true, pending: false }))
columns.push({ env: qa, checked: false, pending: true })

it('marks a key where a lease returns it, and says why it is missing elsewhere', async () => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  await act(async () => {
    root.render(
      <table>
        <tbody>
          <AppDynamicSecretKeyRow
            index={0}
            depth={0}
            keyName="AWS_IAM_USERNAME"
            envs={[
              { env: dev, dynamicSecret: dynamicSecret('AWS_IAM_USERNAME', 'AWS_ACCESS_KEY_ID') },
              { env: staging, dynamicSecret: null },
              { env: prod, dynamicSecret: null },
              { env: qa, dynamicSecret: dynamicSecret('AWS_IAM_USERNAME', 'AWS_ACCESS_KEY_ID') },
            ]}
            name="AWS IAM credentials"
            otherKeysEnvIds={['staging']}
            columns={columns}
          />
        </tbody>
      </table>
    )
  })

  const [, inDev, inStaging, inProd, inQa] = [...container.querySelectorAll('td')]
  expect(inDev.textContent).toContain('••••••')
  // Staging's own maps other keys, in a group of its own
  expect(inStaging.textContent).not.toContain('•')
  expect(inStaging.querySelector('[title]')?.getAttribute('title')).toBe(
    'AWS IAM credentials maps other keys in Staging'
  )
  expect(inProd.querySelector('[title]')?.getAttribute('title')).toBe(
    "This dynamic secret isn't set up in Production"
  )
  // What QA holds isn't known yet: it says so, and offers nothing
  expect(inQa.getAttribute('title')).toBe('Loading QA…')
  expect(inQa.querySelector('button')).toBeNull()

  await act(async () => root.unmount())
  container.remove()
})

it('leaves the lane of an env that is scheduled for deletion empty', async () => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const deleted = {
    id: 'staging',
    name: 'Staging',
    envType: 'STAGING',
    index: 1,
    deletedAt: '2026-11-22T12:00:00Z',
    deletionScheduledFor: '2026-11-23T12:00:00Z',
    deletionDelayed: true,
    canRestore: true,
  }
  await act(async () => {
    root.render(
      <table>
        <tbody>
          <AppDynamicSecretKeyRow
            index={0}
            depth={0}
            keyName="AWS_IAM_USERNAME"
            envs={[{ env: dev, dynamicSecret: dynamicSecret('AWS_IAM_USERNAME') }]}
            name="AWS IAM credentials"
            otherKeysEnvIds={[]}
            columns={[
              { env: dev, checked: true, pending: false },
              { env: staging, checked: false, pending: false, deleted },
            ]}
          />
        </tbody>
      </table>
    )
  })

  const [, inDev, inStaging] = [...container.querySelectorAll('td')]
  expect(inDev.textContent).toContain('••••••')
  // Nothing to click through to
  expect(inStaging.querySelector('button')).toBeNull()
  expect(inStaging.getAttribute('title')).toBe(
    "Staging: Deletion delayed: Phase couldn't revoke some credentials"
  )

  await act(async () => root.unmount())
  container.remove()
})
