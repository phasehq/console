import { FormEvent, useContext, useRef, useState } from 'react'
import { ApolloError, useMutation, useQuery } from '@apollo/client'
import { toast } from 'react-toastify'
import { FaCheck, FaSyncAlt } from 'react-icons/fa'
import { Alert } from '@/components/common/Alert'
import { Button } from '@/components/common/Button'
import GenericDialog from '@/components/common/GenericDialog'
import { Textarea } from '@/components/common/TextArea'
import { organisationContext } from '@/contexts/organisationContext'
import { ActivateLicenseOp } from '@/graphql/mutations/billing/activateLicense.gql'
import { GetOrganisations } from '@/graphql/queries/getOrganisations.gql'
import { GetInstanceLicense } from '@/graphql/queries/organisation/getInstanceLicense.gql'
import { GetOrgLicense } from '@/graphql/queries/organisation/getOrganisationLicense.gql'
import { GetOrganisationPlan } from '@/graphql/queries/organisation/getOrganisationPlan.gql'
import { userHasPermission } from '@/utils/access/permissions'

const ENV_VAR = 'PHASE_LICENSE_OFFLINE'

const LINK_STYLE = 'font-medium underline hover:no-underline'

/** Self-hosted: how to get a license, and a form to activate or renew one. */
export const LicenseActivation = ({
  renew = false,
  onSuccess,
}: {
  renew?: boolean
  onSuccess?: () => void
}) => {
  const { activeOrganisation } = useContext(organisationContext)

  const [licenseKey, setLicenseKey] = useState('')
  const [error, setError] = useState<string | null>(null)

  const [activateLicense, { loading }] = useMutation(ActivateLicenseOp)
  const { data: licenseData } = useQuery(GetOrgLicense, {
    variables: { organisationId: activeOrganisation?.id },
    skip: !activeOrganisation,
    fetchPolicy: 'cache-and-network',
  })
  const { data: instanceData } = useQuery(GetInstanceLicense, { fetchPolicy: 'cache-and-network' })

  if (!activeOrganisation) return null

  const userCanUpdateBilling = userHasPermission(
    activeOrganisation.role?.permissions,
    'Billing',
    'update'
  )

  const license = licenseData?.organisationLicense ?? null
  const envLicense = instanceData?.license?.fromEnvironment ? instanceData.license : null
  const envLicenseIsCurrent = !!license && envLicense?.id === license.id
  const envLicenseIsReplaced =
    !!license &&
    !!envLicense &&
    !envLicenseIsCurrent &&
    envLicense.organisationName === activeOrganisation.name

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setError(null)

    const variables = { organisationId: activeOrganisation.id }
    try {
      await activateLicense({
        variables: { ...variables, license: licenseKey },
        // The error is shown next to the field instead.
        context: { suppressGlobalErrorToast: true },
        refetchQueries: [
          { query: GetOrgLicense, variables },
          { query: GetOrganisationPlan, variables },
          { query: GetOrganisations },
          { query: GetInstanceLicense },
        ],
        awaitRefetchQueries: true,
      })
    } catch (e) {
      setError((e as ApolloError).message)
      return
    }

    toast.success(renew ? 'License renewed' : 'License activated')
    setLicenseKey('')
    onSuccess?.()
  }

  return (
    <div className="space-y-4">
      <Alert variant="info" size="sm" icon>
        <div>
          Please contact us at{' '}
          <a href="mailto:info@phase.dev" className={LINK_STYLE}>
            info@phase.dev
          </a>{' '}
          or get in touch via{' '}
          <a href="https://slack.phase.dev" className={LINK_STYLE} target="_blank" rel="noreferrer">
            Slack
          </a>{' '}
          to request {renew ? 'a renewal' : 'an upgrade'}.
        </div>
      </Alert>

      {userCanUpdateBilling && (
        <form onSubmit={handleSubmit} className="space-y-3">
          <div className="space-y-1">
            <Textarea
              id="license-key"
              label="License key"
              value={licenseKey}
              setValue={(value) => {
                setLicenseKey(value)
                setError(null)
              }}
              placeholder="phase_license:v1:..."
              rows={5}
              required
              spellCheck={false}
              autoComplete="off"
              className="font-mono text-xs break-all ph-no-capture"
            />

            {envLicenseIsCurrent && (
              <p className="text-xs text-neutral-500">
                The current license comes from the <code className="font-mono">{ENV_VAR}</code>{' '}
                environment variable. A license key activated here replaces it.
              </p>
            )}

            {envLicenseIsReplaced && (
              <p className="text-xs text-neutral-500">
                <code className="font-mono">{ENV_VAR}</code> is still set to an earlier license (
                <code className="font-mono break-all">{envLicense.id}</code>). It is no longer in
                use and can be removed.
              </p>
            )}
          </div>

          {error && (
            <Alert variant="danger" size="sm" icon>
              <span role="alert">{error}</span>
            </Alert>
          )}

          <div className="flex justify-end">
            <Button
              type="submit"
              variant="primary"
              icon={renew ? FaSyncAlt : FaCheck}
              isLoading={loading}
              disabled={!licenseKey.trim()}
            >
              {renew ? 'Renew license' : 'Activate license'}
            </Button>
          </div>
        </form>
      )}
    </div>
  )
}

/** Self-hosted: the way to a new license key for an organisation that has one. */
export const RenewLicenseDialog = () => {
  const { activeOrganisation } = useContext(organisationContext)
  const dialogRef = useRef<{ closeModal: () => void }>(null)

  return (
    <GenericDialog
      title="Renew license"
      buttonVariant="secondary"
      buttonContent="Renew license"
      buttonProps={{ icon: FaSyncAlt }}
      size="sm"
      ref={dialogRef}
    >
      <div className="space-y-4">
        <div className="text-neutral-500 text-sm">
          Paste a new license key to renew the license for {activeOrganisation?.name}.
        </div>
        <LicenseActivation renew onSuccess={() => dialogRef.current?.closeModal()} />
      </div>
    </GenericDialog>
  )
}
