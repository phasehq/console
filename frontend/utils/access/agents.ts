import { userHasPermission } from './permissions'

type OrganisationAccess = {
  memberId?: string | null
  role?: { permissions?: string | null } | null
}

export const userHasOrganisationAgentPermission = (
  organisation: OrganisationAccess | null | undefined,
  action: string
) => {
  const organisationPermissions = organisation?.role?.permissions
  return !!organisationPermissions && userHasPermission(organisationPermissions, 'Agents', action)
}
