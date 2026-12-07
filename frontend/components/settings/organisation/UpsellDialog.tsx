import { ApiOrganisationPlanChoices } from '@/apollo/graphql'
import GenericDialog from '@/components/common/GenericDialog'
import { organisationContext } from '@/contexts/organisationContext'
import { GetOrganisationPlan } from '@/graphql/queries/organisation/getOrganisationPlan.gql'
import { isCloudHosted } from '@/utils/appConfig'
import { useQuery } from '@apollo/client'
import { ReactNode, useContext, useRef, forwardRef, useImperativeHandle } from 'react'
import dynamic from 'next/dynamic'
import { userHasPermission } from '@/utils/access/permissions'
import { EmptyState } from '@/components/common/EmptyState'
import { FaBan } from 'react-icons/fa6'
import Spinner from '@/components/common/Spinner'

const UpgradeDialog = dynamic(() => import('@/ee/billing/UpgradeDialog'), {
  loading: () => (
    <div className="flex justify-center py-10">
      <Spinner size="md" />
    </div>
  ),
})

const LicenseActivation = dynamic(
  () => import('@/ee/billing/LicenseActivation').then((module) => module.LicenseActivation),
  {
    loading: () => (
      <div className="flex justify-center py-10">
        <Spinner size="md" />
      </div>
    ),
  }
)

export type UpsellDialogHandle = {
  openModal: () => void
  closeModal: () => void
}

interface UpsellDialogProps {
  title?: string
  buttonLabel?: ReactNode
  buttonVariant?: 'primary' | 'secondary' | 'outline' | 'danger' | 'ghost'
  targetPlan?: ApiOrganisationPlanChoices
}

export const UpsellDialog = forwardRef<UpsellDialogHandle, UpsellDialogProps>(
  ({ title, buttonLabel, buttonVariant, targetPlan }, ref) => {
    const { activeOrganisation } = useContext(organisationContext)

    const userCanUpdateBilling = activeOrganisation
      ? userHasPermission(activeOrganisation.role?.permissions, 'Billing', 'update')
      : false

    const dialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)

    const openModal = () => dialogRef.current?.openModal()
    const closeModal = () => dialogRef.current?.closeModal()

    useImperativeHandle(ref, () => ({ openModal, closeModal }), [])

    const { data, loading } = useQuery(GetOrganisationPlan, {
      variables: { organisationId: activeOrganisation?.id },
      skip: !activeOrganisation,
      fetchPolicy: 'cache-and-network',
    })

    if (!activeOrganisation || loading) return <></>

    const resolvedTarget: ApiOrganisationPlanChoices =
      targetPlan ??
      (activeOrganisation.plan === ApiOrganisationPlanChoices.Fr
        ? isCloudHosted()
          ? ApiOrganisationPlanChoices.Pr
          : ApiOrganisationPlanChoices.En
        : ApiOrganisationPlanChoices.En)

    // A Free organisation can move to either paid plan, so only name one when the caller does
    const anyPaidPlan =
      !title && !targetPlan && activeOrganisation.plan === ApiOrganisationPlanChoices.Fr

    const targetLabel =
      resolvedTarget === ApiOrganisationPlanChoices.En ? 'Enterprise' : 'Pro'

    return (
      <GenericDialog
        title={title || (anyPaidPlan ? 'Upgrade' : `Upgrade to ${targetLabel}`)}
        buttonVariant={buttonVariant || 'primary'}
        buttonContent={buttonLabel}
        size="sm"
        onClose={() => {}}
        ref={dialogRef}
      >
        <div className="space-y-4">
          <div className="text-neutral-500 text-sm">
            {anyPaidPlan
              ? 'Get access to the features in Phase Pro or Enterprise'
              : `Get access to all the features in Phase ${targetLabel}`}
          </div>
          {isCloudHosted() ? (
            userCanUpdateBilling ? (
              <UpgradeDialog
                userCount={data.organisationPlan?.seatsUsed?.total}
                onSuccess={closeModal}
                targetPlan={resolvedTarget}
              />
            ) : (
              <EmptyState
                title="Access restricted"
                subtitle="You don't have the permissions required to update billing information in this organisation. Please contact an administrator to upgrade your organisation plan."
                graphic={
                  <div className="text-neutral-300 dark:text-neutral-700 text-7xl text-center">
                    <FaBan />
                  </div>
                }
              >
                <></>
              </EmptyState>
            )
          ) : (
            <LicenseActivation onSuccess={closeModal} />
          )}
        </div>
      </GenericDialog>
    )
  }
)

UpsellDialog.displayName = 'UpsellDialog'
