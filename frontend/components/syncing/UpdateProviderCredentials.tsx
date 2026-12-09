import { ProviderCredentialsType } from '@/apollo/graphql'
import { Button } from '@/components/common/Button'
import { useContext, useEffect, useState } from 'react'
import { FaCheck } from 'react-icons/fa'
import GetServerKey from '@/graphql/queries/syncing/getServerKey.gql'
import GetSavedCredentials from '@/graphql/queries/syncing/getSavedCredentials.gql'

import UpdateProviderCreds from '@/graphql/mutations/syncing/updateProviderCreds.gql'
import ValidateRotationCredentials from '@/graphql/mutations/syncing/validateRotationCredentials.gql'
import GenerateAwsExternalId from '@/graphql/mutations/syncing/aws/generateAwsExternalId.gql'
import { useMutation, useQuery } from '@apollo/client'
import { toast } from 'react-toastify'
import { Input } from '@/components/common/Input'
import { encryptProviderCredentials, isCredentialSecret } from '@/utils/syncing/general'
import { organisationContext } from '@/contexts/organisationContext'
import { userHasPermission } from '@/utils/access/permissions'
import { ProviderIcon } from './ProviderIcon'
import { AWSRegionPicker } from './AWS/AWSRegionPicker'
import { AWSExternalIdField } from './AWS/AWSExternalIdField'
import { DatadogSitePicker } from './Datadog/DatadogSitePicker'
import { DeleteProviderCredentialDialog } from './DeleteProviderCredentialDialog'
import { GCPWorkloadIdentityDetails } from './GCP/GCPWorkloadIdentityDetails'
import { isEqual } from 'lodash'

interface CredentialState {
  [key: string]: string
}

export const UpdateProviderCredentials = (props: { credential: ProviderCredentialsType }) => {
  const { credential } = props

  const { activeOrganisation: organisation } = useContext(organisationContext)

  const { data } = useQuery(GetServerKey)
  const [updateCredentials] = useMutation(UpdateProviderCreds)
  const [validateRotationCreds] = useMutation(ValidateRotationCredentials)
  const [generateExternalId, { loading: generatingExternalId }] =
    useMutation(GenerateAwsExternalId)
  const [name, setName] = useState<string>(credential.name)
  // credentials is withheld (null) without IntegrationCredentials read
  const [credentials, setCredentials] = useState<CredentialState>(
    JSON.parse(credential.credentials || '{}') ?? {}
  )

  const [credentialsUpdated, setCredentialsUpdated] = useState(false)
  const [validating, setValidating] = useState(false)
  const [validationError, setValidationError] = useState<string | null>(null)

  const ROTATION_PROVIDER_IDS = ['litellm', 'openai']

  useEffect(() => {
    const credsAreEqual = isEqual(credentials, JSON.parse(credential.credentials || '{}') ?? {})
    const nameIsEqual = isEqual(name, credential.name)

    setCredentialsUpdated(!credsAreEqual || !nameIsEqual)
  }, [credentials, credential.credentials, credential.name, name])

  const handleCredentialChange = (key: string, value: string) => {
    setValidationError(null)
    setCredentials({ ...credentials, [key]: value })
  }

  const handleNameChange = (newName: string) => {
    setName(newName)
  }

  const savedExternalId = (JSON.parse(credential.credentials || '{}') ?? {})['external_id'] || ''

  // Only Phase makes External IDs. The new one replaces the saved one when
  // the credential is saved, so the role has to trust it by then.
  const handleGenerateExternalId = async () => {
    try {
      const { data } = await generateExternalId({
        variables: { organisationId: organisation!.id },
      })
      const externalId = data?.generateAwsExternalId?.externalId
      if (externalId) handleCredentialChange('external_id', externalId)
    } catch (err) {
      setValidationError(
        err instanceof Error ? err.message : 'Could not generate an External ID.'
      )
    }
  }

  const handleSaveUpdatedCredentials = async () => {
    setValidationError(null)

    const encryptedCredentials = JSON.stringify(
      await encryptProviderCredentials(credential.provider!, credentials, data.serverPublicKey)
    )

    if (credential.provider && ROTATION_PROVIDER_IDS.includes(credential.provider.id!)) {
      setValidating(true)
      try {
        const { data: validationData } = await validateRotationCreds({
          variables: {
            organisationId: organisation!.id,
            providerId: credential.provider.id,
            credentials: encryptedCredentials,
          },
        })
        const result = validationData?.validateRotationCredentials
        if (!result?.valid) {
          setValidationError(
            result?.error ||
              'The provider rejected these credentials. Verify the key is correct.'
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

    setValidating(true)
    try {
      await updateCredentials({
        variables: {
          credentialId: credential.id,
          name,
          credentials: encryptedCredentials,
        },
        refetchQueries: [{ query: GetSavedCredentials, variables: { orgId: organisation!.id } }],
      })
    } catch (err) {
      setValidationError(err instanceof Error ? err.message : 'Failed to save credentials.')
      return
    } finally {
      setValidating(false)
    }
    setCredentialsUpdated(false)
    toast.success('Saved credentials')
  }

  const allowEdit = userHasPermission(
    organisation?.role?.permissions,
    'IntegrationCredentials',
    'update'
  )

  const allowDelete = userHasPermission(
    organisation?.role?.permissions,
    'IntegrationCredentials',
    'delete'
  )

  return (
    <div className="space-y-4 w-full pt-4">
      <div className="text-black dark:text-white font-semibold text-xl flex justify-between">
        <div className="flex items-center gap-2">
          {' '}
          <ProviderIcon providerId={credential.provider?.id!} /> {credential.provider?.name}{' '}
          Credentials
        </div>
      </div>

      <Input
        required
        value={name}
        setValue={(value) => handleNameChange(value)}
        label="Name"
        readOnly={!allowEdit}
        disabled={!allowEdit}
      />

      {/* Render all expected and optional credential fields (except region and
          the Datadog site, which get dedicated pickers) */}
      {credential.provider?.expectedCredentials.concat(credential.provider?.optionalCredentials || []).filter(field => field !== 'region' && !(credential.provider?.id === 'datadog' && field === 'site') && credential.provider?.id !== 'gcp' && !(credential.provider?.id === 'aws_assume_role' && field === 'external_id')).map((credentialKey: string) => {
        const isRequired = credential.provider?.expectedCredentials.includes(credentialKey) ?? false
        const isOptional = credential.provider?.optionalCredentials?.includes(credentialKey) ?? false
        
        return (
          <Input
            key={credentialKey}
            value={credentials[credentialKey] || ''}
            setValue={(value) => handleCredentialChange(credentialKey, value)}
            label={`${credentialKey.replace(/_/g, ' ').toUpperCase()}${isOptional ? ' (Optional)' : ''}`}
            required={isRequired}
            secret={isCredentialSecret(credentialKey)}
            readOnly={!allowEdit}
            disabled={!allowEdit}
          />
        )
      })}

      {credential.provider?.id === 'aws_assume_role' && credential.credentials && (
        <AWSExternalIdField
          externalId={credentials['external_id'] || ''}
          placeholder="None"
          action={
            allowEdit && (
              <Button
                variant="ghost"
                type="button"
                onClick={handleGenerateExternalId}
                isLoading={generatingExternalId}
              >
                {savedExternalId ? 'Regenerate' : 'Generate'}
              </Button>
            )
          }
        >
          {(credentials['external_id'] || '') !== savedExternalId ? (
            <>
              Add this new ID to your role&apos;s trust policy as the <code>sts:ExternalId</code>{' '}
              condition, then save. Phase stops sending the old one once you save.
            </>
          ) : savedExternalId ? (
            <>
              Phase sends this ID when it assumes the role. The role&apos;s trust policy should
              require it as the <code>sts:ExternalId</code> condition.
            </>
          ) : (
            <>
              This credential has no External ID. Generate one and add it to your role&apos;s
              trust policy as the <code>sts:ExternalId</code> condition.
            </>
          )}
        </AWSExternalIdField>
      )}
      {(credential.provider?.id === 'aws' || credential.provider?.id === 'aws_assume_role') && (
        <AWSRegionPicker
          value={credentials['region']}
          onChange={(region) => handleCredentialChange('region', region)}
        />
      )}
      {/* Google Cloud: only the provider name is editable; Phase minted the rest */}
      {credential.provider?.id === 'gcp' && credential.credentials && (
        <>
          <Input
            value={credentials['workload_identity_provider'] || ''}
            setValue={(value) => handleCredentialChange('workload_identity_provider', value)}
            label="WORKLOAD IDENTITY PROVIDER"
            required
            readOnly={!allowEdit}
            disabled={!allowEdit}
          />
          <GCPWorkloadIdentityDetails credentials={credentials} />
        </>
      )}
      {credential.provider?.id === 'datadog' && (
        <DatadogSitePicker
          value={credentials['site']}
          onChange={(site) => handleCredentialChange('site', site)}
          disabled={!allowEdit}
        />
      )}
      {validationError && (
        <div
          className="rounded-md border border-red-500/40 bg-red-500/10 px-3 py-2 text-2xs text-red-600 dark:text-red-300"
          role="alert"
        >
          {validationError}
        </div>
      )}
      <div className="flex justify-between pt-6">
        <div>
          {allowDelete && (
            <DeleteProviderCredentialDialog credential={credential} orgId={organisation!.id} />
          )}
        </div>
        <Button
          disabled={!credentialsUpdated || validating}
          variant="primary"
          onClick={handleSaveUpdatedCredentials}
          isLoading={validating}
        >
          <FaCheck /> {validating ? 'Validating…' : 'Save'}
        </Button>
      </div>
    </div>
  )
}
