from graphql import GraphQLError

from api.models import (
    CustomUser,
    NetworkAccessPolicy,
    Organisation,
    OrganisationMember,
)
from api.utils.access.ip import get_client_ip
from api.utils.access.permissions import (
    account_can_access_agent,
    account_can_access_workflow,
    role_has_permission,
)


def require_network_access(info, member):
    """Hold a member to their network access policies.

    Agent operations name an Agent, a Workflow, a Connection, a request or a
    token as often as an organisation. Each resolves its member through
    ``organisation_member``, so the policies are checked there: the member's
    own and, on Enterprise, the organisation-wide ones, as one set.
    """

    organisation = member.organisation
    if organisation.plan == Organisation.FREE_PLAN:
        return
    request = info.context
    checked = getattr(request, "_agent_network_checked", None)
    if not isinstance(checked, set):
        checked = set()
        try:
            request._agent_network_checked = checked
        except AttributeError:
            pass
    key = str(organisation.id)
    if key in checked:
        return

    from backend.graphene.middleware import IPRestrictedError
    from ee.access.utils.network import is_ip_allowed

    policies = list(member.network_policies.filter(organisation=organisation))
    if organisation.plan == Organisation.ENTERPRISE_PLAN:
        policies += list(
            NetworkAccessPolicy.objects.filter(
                organisation=organisation, is_global=True
            )
        )
    if policies and not is_ip_allowed(get_client_ip(request), policies):
        raise IPRestrictedError(organisation.name)
    checked.add(key)


def organisation_member(info, organisation_id):
    user = getattr(info.context, "user", None)
    if not isinstance(user, CustomUser):
        raise GraphQLError("AI Agent Console operations require human authentication")
    try:
        member = OrganisationMember.objects.select_related("role", "organisation").get(
            organisation_id=organisation_id,
            user=user,
            deleted_at__isnull=True,
        )
    except OrganisationMember.DoesNotExist as exc:
        raise GraphQLError("You don't have access to this organisation") from exc
    require_network_access(info, member)
    info.context._org_member = member
    return member


def organisation_for(info, organisation_id, action, resource):
    member = organisation_member(info, organisation_id)
    require_role(member, action, resource)
    return member.organisation, member


def require_role(member, action, resource):
    if not role_has_permission(member.role, action, resource):
        raise GraphQLError(f"You don't have permission to {action} {resource}")


def require_agent(member, agent, action="read"):
    if not account_can_access_agent(member, agent, action):
        raise GraphQLError(f"You don't have permission to {action} this Agent")
    return agent


def require_workflow(member, workflow, action="read"):
    if not account_can_access_workflow(member, workflow, action):
        raise GraphQLError(f"You don't have permission to {action} this Workflow")
    return workflow


def same_id(left, right):
    return str(left) == str(right)
