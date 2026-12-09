import { ProviderType } from '@/apollo/graphql'
import GetProviderList from '@/graphql/queries/syncing/getProviders.gql'
import GetSavedCredentials from '@/graphql/queries/syncing/getSavedCredentials.gql'
import SaveNewProviderCreds from '@/graphql/mutations/syncing/saveNewProviderCreds.gql'
import ValidateRotationCredentials from '@/graphql/mutations/syncing/validateRotationCredentials.gql'
import { useState, useEffect, useContext, Fragment } from 'react'
import { FaArrowRight } from 'react-icons/fa'
import { Button } from '../common/Button'
import { useMutation, useQuery } from '@apollo/client'
import { Input } from '../common/Input'
import { organisationContext } from '@/contexts/organisationContext'
import { toast } from 'react-toastify'
import { encryptProviderCredentials, isCredentialSecret } from '@/utils/syncing/general'
import { Card } from '../common/Card'
import { ProviderIcon } from './ProviderIcon'
import { AWSRegionPicker } from './AWS/AWSRegionPicker'
import { DatadogSitePicker } from './Datadog/DatadogSitePicker'
import { awsRegions } from '@/utils/syncing/aws'
import { datadogSites } from '@/utils/syncing/datadog'
import Link from 'next/link'
import { SetupGhAuth } from './GitHub/SetupGhAuth'
import { SetupAWSAuth } from './AWS/SetupAWSAuth'
import { SetupGCPAuth } from './GCP/SetupGCPAuth'
import { MdMenuBook } from 'react-icons/md'
import { Tab } from '@headlessui/react'
import clsx from 'clsx'

interface CredentialState {
  [key: string]: string
}

export type CreatedProviderCredential = {
  id: string
  name: string
  providerId: string
  revision: string
}

export const ProviderCard = (props: { provider: ProviderType }) => {
  const { provider } = props

  return (
    <Card>
      <div className="flex flex-auto gap-3 cursor-pointer">
        <div className="text-2xl">
          <ProviderIcon providerId={provider.id} />
        </div>
        <div className="flex flex-col gap-3 text-left">
          <div>
            <div className="text-black dark:text-white text-sm font-semibold">{provider.name}</div>
            <div className="text-neutral-500 text-2xs">
              Set up authentication credentials to integrate with {provider.name}.
            </div>
          </div>
          <div className="text-emerald-500 flex items-center gap-1 font-medium text-sm">
            Create <FaArrowRight />
          </div>
        </div>
      </div>
    </Card>
  )
}

export const CreateProviderCredentials = (props: {
  provider?: ProviderType | null
  initialProvider?: ProviderType | null
  initialName?: string
  /** The initial provider names the exact credential type, e.g. AWS access keys. */
  exactProvider?: boolean
  onComplete: (credential?: CreatedProviderCredential) => void
}) => {
  const { activeOrganisation: organisation } = useContext(organisationContext)

  const [provider, setProvider] = useState<ProviderType | null>(
    props.initialProvider ?? props.provider ?? null
  )
  const [authMethod, setAuthMethod] = useState<'oauth' | 'token'>('token')
  const [name, setName] = useState<string>(props.initialName || '')
  const [credentials, setCredentials] = useState<CredentialState>({})

  const { data: providersData } = useQuery(GetProviderList)
  const [saveNewCreds] = useMutation(SaveNewProviderCreds)
  const [validateRotationCreds] = useMutation(ValidateRotationCredentials)

  const ROTATION_PROVIDER_IDS = ['litellm', 'openai']

  const [validating, setValidating] = useState(false)
  const [validationError, setValidationError] = useState<string | null>(null)

  const providers: ProviderType[] = providersData?.providers ?? []

  useEffect(() => {
    const handleProviderChange = (provider: ProviderType) => {
      setProvider(provider)
      const initialCredentials: CredentialState = {}
      provider.expectedCredentials!.forEach((cred) => {
        initialCredentials[cred] = '' // Initialize each credential with an empty string
      })
      if (provider.optionalCredentials) {
        provider.optionalCredentials!.forEach((cred) => {
          initialCredentials[cred] = ''
        })
      }
      if (provider.id === 'aws' || provider.id === 'aws_assume_role')
        initialCredentials['region'] = awsRegions[0].region
      // Child effects run first — the picker's mount default would be wiped
      // by the reset below, saving the credential with site ''.
      if (provider.id === 'datadog') initialCredentials['site'] = datadogSites[0].site
      setCredentials(initialCredentials)

      setName((currentName) => currentName || props.initialName || `${provider.name} credentials`)

      // OAuth leaves the page, so a caller waiting for the credential would never get it.
      if (provider.id === 'github' && !props.exactProvider) {
        setAuthMethod('oauth')
      } else {
        setAuthMethod('token')
      }
    }
    if (provider) handleProviderChange(provider)
  }, [provider, props.initialName, props.exactProvider])

  const handleCredentialChange = (key: string, value: string) => {
    setCredentials({ ...credentials, [key]: value })
  }

  const reset = () => {
    setProvider(null)
    setName(props.initialName || '')
  }

  const docsLink = (provider: ProviderType) => {
    if (provider.id === 'cloudflare')
      return 'https://docs.phase.dev/integrations/platforms/cloudflare-pages'
    else if (provider.id === 'aws' || provider.id === 'aws_assume_role')
      return 'https://docs.phase.dev/integrations/platforms/aws-secrets-manager'
    else if (provider.id === 'hashicorp_vault')
      return 'https://docs.phase.dev/integrations/platforms/hashicorp-vault'
    else if (provider.id === 'hashicorp_nomad')
      return 'https://docs.phase.dev/integrations/platforms/hashicorp-nomad'
    else if (provider.id === 'github')
      return 'https://docs.phase.dev/integrations/platforms/github-actions'
    else if (provider.id === 'gitlab')
      return 'https://docs.phase.dev/integrations/platforms/gitlab-ci'
    else if (provider.id === 'railway')
      return 'https://docs.phase.dev/integrations/platforms/railway'
    else if (provider.id === 'vercel') return 'https://docs.phase.dev/integrations/platforms/vercel'
    else if (provider.id === 'gcp')
      return 'https://docs.phase.dev/integrations/platforms/gcp-secret-manager'
    else if (provider.id === 'coolify')
      return 'https://docs.phase.dev/integrations/platforms/coolify'
    else return 'https://docs.phase.dev/integrations'
  }

  const handleClickBack = () => {
    setProvider(null)
    setName(props.initialName || '')
  }

  const handleSubmit = async (e: { preventDefault: () => void }) => {
    e.preventDefault()

    if (provider === null) {
      return false
    }

    setValidationError(null)

    const encryptedCredentialsObj = await encryptProviderCredentials(
      provider,
      credentials,
      providersData.serverPublicKey
    )
    const encryptedCredentials = JSON.stringify(encryptedCredentialsObj)

    if (ROTATION_PROVIDER_IDS.includes(provider.id)) {
      setValidating(true)
      try {
        const { data: validationData } = await validateRotationCreds({
          variables: {
            organisationId: organisation!.id,
            providerId: provider.id,
            credentials: encryptedCredentials,
          },
        })
        const result = validationData?.validateRotationCredentials
        if (!result?.valid) {
          setValidationError(
            result?.error || 'The provider rejected these credentials. Verify the key is correct.'
          )
          return
        }
      } catch (err) {
        setValidationError('Could not reach the provider to validate credentials.')
        return
      } finally {
        setValidating(false)
      }
    }

    const result = await saveNewCreds({
      variables: {
        orgId: organisation!.id,
        provider: provider?.id,
        name,
        credentials: encryptedCredentials,
      },
      refetchQueries: [
        {
          query: GetSavedCredentials,
          variables: {
            orgId: organisation!.id,
          },
        },
      ],
    })

    toast.success(`Saved ${name}`)
    const created = result.data?.createProviderCredentials?.credential
    props.onComplete(
      created?.id && created.revision
        ? { id: created.id, name, providerId: provider.id, revision: created.revision }
        : undefined
    )
  }

  const supportedAuthMethods = provider?.authScheme?.split(',') || []

  const toggleAuthMethod = () =>
    setAuthMethod((prevAuthMethod) => (prevAuthMethod === 'oauth' ? 'token' : 'oauth'))

  if (provider?.id === 'aws' || provider?.id === 'aws_assume_role') {
    return (
      <SetupAWSAuth
        provider={provider}
        serverPublicKey={providersData.serverPublicKey}
        initialName={props.initialName}
        exactProvider={props.exactProvider}
        onComplete={props.onComplete}
        onBack={handleClickBack}
      />
    )
  }

  if (provider?.id === 'gcp') {
    return (
      <SetupGCPAuth
        provider={provider}
        serverPublicKey={providersData.serverPublicKey}
        onComplete={props.onComplete}
        onBack={handleClickBack}
      />
    )
  }

  return (
    <>
      <form className="space-y-6" onSubmit={handleSubmit}>
        {provider && (
          <div className="border-b border-neutral-500/20 pb-4 flex items-center justify-between">
            <div className="flex items-center gap-2 text-base">
              <ProviderIcon providerId={provider.id} />
              <span className="font-semibold text-black dark:text-white">{provider.name}</span>
            </div>
            <Link href={docsLink(provider)} target="_blank">
              <Button type="button" variant="outline">
                <MdMenuBook className="my-1 shrink-0" />
                Docs
              </Button>
            </Link>
          </div>
        )}

        {provider === null && (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {providers
              .filter((provider) => provider.id !== 'aws_assume_role')
              .map((provider) => (
                <button key={provider.id} type="button" onClick={() => setProvider(provider)}>
                  <ProviderCard provider={provider} />
                </button>
              ))}
          </div>
        )}

        {provider && supportedAuthMethods.length > 1 && (
          <Tab.Group selectedIndex={authMethod === 'oauth' ? 0 : 1} onChange={toggleAuthMethod}>
            <Tab.List className="flex gap-2 w-full border-b border-neutral-500/20">
              <Tab as={Fragment}>
                {({ selected }) => (
                  <div
                    className={clsx(
                      'p-2 text-xs font-medium border-b focus:outline-none text-black dark:text-white',
                      selected
                        ? 'border-emerald-500 font-semibold text-emerald-500'
                        : ' border-transparent cursor-pointer'
                    )}
                  >
                    OAuth
                  </div>
                )}
              </Tab>

              <Tab as={Fragment}>
                {({ selected }) => (
                  <div
                    className={clsx(
                      'p-2 text-xs font-medium border-b focus:outline-none text-black dark:text-white',
                      selected
                        ? 'border-emerald-500 font-semibold'
                        : ' border-transparent cursor-pointer'
                    )}
                  >
                    Access Token
                  </div>
                )}
              </Tab>
            </Tab.List>
          </Tab.Group>
        )}

        {authMethod === 'token' &&
          provider?.expectedCredentials
            .filter(
              (credential) =>
                credential !== 'region' && !(provider?.id === 'datadog' && credential === 'site')
            )
            .map((credential) => (
              <Input
                key={credential}
                value={credentials[credential] ?? ''}
                setValue={(value) => handleCredentialChange(credential, value)}
                label={credential.replace(/_/g, ' ').toUpperCase()}
                required
                secret={isCredentialSecret(credential, provider.nonSensitiveCredentials)}
              />
            ))}

        {authMethod === 'token' &&
          provider?.optionalCredentials
            .filter((credential) => credential !== 'region')
            .map((credential) => (
              <Input
                key={credential}
                value={credentials[credential] ?? ''}
                setValue={(value) => handleCredentialChange(credential, value)}
                label={`${credential.replace(/_/g, ' ').toUpperCase()} (Optional)`}
                secret={isCredentialSecret(credential, provider.nonSensitiveCredentials)}
              />
            ))}

        {(provider?.id === 'aws' || provider?.id === 'aws_assume_role') && (
          <AWSRegionPicker
            value={credentials['region']}
            onChange={(region) => handleCredentialChange('region', region)}
          />
        )}

        {provider?.id === 'datadog' && (
          <DatadogSitePicker
            value={credentials['site']}
            onChange={(site) => handleCredentialChange('site', site)}
          />
        )}

        {provider && authMethod === 'token' && (
          <Input required value={name} setValue={(value) => setName(value)} label="Name" />
        )}

        {validationError && authMethod === 'token' && (
          <div
            className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-2xs text-red-600 dark:text-red-300"
            role="alert"
          >
            {validationError}
          </div>
        )}

        {provider && authMethod === 'token' && (
          <div className="flex justify-between">
            <Button variant="secondary" type="button" onClick={handleClickBack}>
              Back
            </Button>

            <Button variant="primary" type="submit" isLoading={validating}>
              {validating ? 'Validating…' : 'Save'}
            </Button>
          </div>
        )}
      </form>
      {provider?.id === 'github' && authMethod === 'oauth' && <SetupGhAuth />}
    </>
  )
}
