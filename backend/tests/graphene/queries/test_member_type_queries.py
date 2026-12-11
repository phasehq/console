"""appEnvironments and environmentKeys look a member up as a user or a
service account; the Agent member type names neither."""

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest
from graphql import GraphQLError


def _info():
    info = MagicMock()
    info.context.user.userId = "user-1"
    return info


@pytest.mark.parametrize(
    "resolver", ["resolve_app_environments", "resolve_environment_keys"]
)
def test_agent_member_type_is_refused(resolver):
    from backend import schema
    from backend.graphene.types import MemberType

    with ExitStack() as stack:
        models = {
            name: stack.enter_context(patch.object(schema, name))
            for name in (
                "App",
                "Environment",
                "EnvironmentKey",
                "OrganisationMember",
                "ServiceAccount",
            )
        }
        stack.enter_context(
            patch.object(schema, "user_has_permission", return_value=True)
        )
        stack.enter_context(
            patch.object(schema, "user_can_access_app", return_value=True)
        )

        with pytest.raises(GraphQLError, match="Agents cannot be app members"):
            getattr(schema.Query, resolver)(
                None,
                _info(),
                app_id="app-1",
                environment_id=None,
                member_id="agent-1",
                member_type=MemberType.AGENT,
            )

    models["OrganisationMember"].objects.get.assert_not_called()
    models["ServiceAccount"].objects.get.assert_not_called()
    models["EnvironmentKey"].objects.filter.assert_not_called()
