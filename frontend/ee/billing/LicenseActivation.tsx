import { FormEvent, useContext, useState } from 'react'
import { ApolloError, useMutation, useQuery } from '@apollo/client'
import { toast } from 'react-toastify'
import { FaCheck, FaSyncAlt, FaTimes } from 'react-icons/fa'
import { ActivatedPhaseLicenseType } from '@/apollo/graphql'
import { Alert } from '@/components/common/Alert'
import { Button } from '@/components/common/Button'
import { Textarea } from '@/components/common/TextArea'
import { organisationContext } from '@/contexts/organisationContext'
import { ActivateLicenseOp } from '@/graphql/mutations/billing/activateLicense.gql'
import { GetOrganisations } from '@/graphql/queries/getOrganisations.gql'
import { GetInstanceLicense } from '@/graphql/queries/organisation/getInstanceLicense.gql'
import { GetOrgLicense } from '@/graphql/queries/organisation/getOrganisationLicense.gql'
import { GetOrganisationPlan } from '@/graphql/queries/organisation/getOrganisationPlan.gql'
import { userHasPermission } from '@/utils/access/permissions'
import { relativeTimeFromDates } from '@/utils/time'
import { License } from './License'

const ENV_VAR = 'PHASE_LICENSE_OFFLINE'

const EXPIRY_WARNING_DAYS = 30
const DAY_MS = 24 * 60 * 60 * 1000

/** Self-hosted: the organisation's license, and a form to activate or renew it. */
export const LicenseActivation = ({ license }: { license: ActivatedPhaseLicenseType | null }) => {
  const { activeOrganisation } = useContext(organisationContext)

  const [licenseKey, setLicenseKey] = useState('')
  const [renewing, setRenewing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [activateLicense, { loading }] = useMutation(ActivateLicenseOp)
  const { data: instanceData } = useQuery(GetInstanceLicense, { fetchPolicy: 'cache-and-network' })

  if (!activeOrganisation) return null

  const userCanUpdateBilling = userHasPermission(
    activeOrganisation.role?.permissions,
    'Billing',
    'update'
  )

  const expiresAt = license ? new Date(license.expiresAt) : null
  const msLeft = expiresAt ? expiresAt.getTime() - Date.now() : 0
  const isExpired = !!license && msLeft < 0
  const expiresSoon = !!license && !isExpired && msLeft < EXPIRY_WARNING_DAYS * DAY_MS

  // A license that is still good keeps the form out of the way until asked for.
  const canCollapse = !!license && !isExpired
  const showForm = userCanUpdateBilling && (!canCollapse || renewing)

  const envLicense = instanceData?.license?.fromEnvironment ? instanceData.license : null
  const envLicenseIsCurrent = !!license && envLicense?.id === license.id
  const envLicenseIsReplaced =
    !!license &&
    !!envLicense &&
    !envLicenseIsCurrent &&
    envLicense.organisationName === activeOrganisation.name

  const closeForm = () => {
    setRenewing(false)
    setLicenseKey('')
    setError(null)
  }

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

    toast.success(license ? 'License renewed' : 'License activated')
    closeForm()
  }

  const submitLabel = license ? 'Renew license' : 'Activate license'

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <div className="font-semibold text-xl">License</div>
        {!license && (
          <p className="text-neutral-500 text-sm">
            {userCanUpdateBilling
              ? `Paste a Phase Pro or Enterprise license key to activate it for ${activeOrganisation.name}.`
              : `No license is activated for ${activeOrganisation.name}.`}
          </p>
        )}
      </div>

      {license && <License license={license} showExpiry />}

      {isExpired && (
        <Alert variant="danger" size="sm" icon>
          This license has expired.{' '}
          {userCanUpdateBilling
            ? 'Paste a new license key to restore your plan.'
            : 'Ask an organisation admin to renew it.'}
        </Alert>
      )}

      {expiresSoon && (
        <Alert variant="warning" size="sm" icon>
          This license expires {relativeTimeFromDates(expiresAt)}. Renew it to keep your plan.
        </Alert>
      )}

      {envLicenseIsCurrent && (
        <Alert variant="info" size="sm" icon>
          <div>
            This license comes from the <code className="font-mono">{ENV_VAR}</code> environment
            variable. A license key activated here replaces it.
          </div>
        </Alert>
      )}

      {envLicenseIsReplaced && (
        <Alert variant="info" size="sm" icon>
          <div>
            <code className="font-mono">{ENV_VAR}</code> is still set to an earlier license (
            <code className="font-mono break-all">{envLicense.id}</code>). It is no longer in use
            and can be removed.
          </div>
        </Alert>
      )}

      {showForm ? (
        <form onSubmit={handleSubmit} className="space-y-3">
          <Textarea
            id="license-key"
            label={license ? 'New license key' : 'License key'}
            value={licenseKey}
            setValue={(value) => {
              setLicenseKey(value)
              setError(null)
            }}
            placeholder="phase_license:v1:..."
            rows={4}
            required
            spellCheck={false}
            autoComplete="off"
            className="font-mono text-xs break-all ph-no-capture"
          />

          {error && (
            <Alert variant="danger" size="sm" icon>
              <span role="alert">{error}</span>
            </Alert>
          )}

          <div className="flex items-center justify-end gap-2">
            {canCollapse && (
              <Button type="button" variant="secondary" icon={FaTimes} onClick={closeForm}>
                Cancel
              </Button>
            )}
            <Button
              type="submit"
              variant="primary"
              icon={license ? FaSyncAlt : FaCheck}
              isLoading={loading}
              disabled={!licenseKey.trim()}
            >
              {submitLabel}
            </Button>
          </div>
        </form>
      ) : (
        userCanUpdateBilling && (
          <div className="flex justify-end">
            <Button variant="secondary" icon={FaSyncAlt} onClick={() => setRenewing(true)}>
              Renew license
            </Button>
          </div>
        )
      )}
    </div>
  )
}
