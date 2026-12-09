"""The request action that gives a Workflow an app's secrets.

An existing app Connection is reused only while its rules are the default, so the
Agent gets what the reviewer saw.
"""

from datetime import timedelta
from uuid import uuid4

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api.models import (
    AgentConnection,
    AgentConnectionEnvironment,
    AgentOrganisationSettings,
    AgentRequest,
    AgentWorkflowGrant,
)
from api.utils.agent_access import (
    MIN_DURATION_SECONDS,
    access_record,
    grant_connection_access,
    iso_timestamp,
)
from api.utils.agent_app_access import (
    ACCESS_LEVELS,
    APP_CLASSES,
    DEFAULT_POLICY,
    WRITE_CLASSES,
    AppAccessError,
    app_grants,
    class_effect,
    connection_name,
    released_classes,
    require_member_can_release,
    require_sse,
    resolve_app,
    resolve_environments,
    reusable_connection,
    set_connection_environments,
)
from api.utils.agent_config import APP_SERVICE_TYPE
from api.utils.agents import file_action_request
from api.utils.asset_visibility import (
    WITHHELD_APP,
    WITHHELD_CONNECTION,
    AppView,
    asset_visibility,
)
from api.utils.agent_config.access_policy import full_policy, live_temporary_allows

from . import ActionError, ActionHandler, AppliedAction, fit_title, register
from .agent_connections import (
    _MAX_DISPLAY_NAME_LENGTH,
    _WITHHELD_OVERRIDE,
    _connection_errors,
    _granted_access,
    _may_read_connections,
    _members,
    _references,
    _refuse_credential_text,
    _refuse_removed_since,
    _removed_since,
    _require,
)
from .agent_grants import _refresh_after_commit


def _app_error(exc):
    return ActionError(str(exc), code=exc.code, not_found=exc.not_found)


def _level_title(access):
    return "Read and write" if access == "read_write" else "Read"


def merge_temporary_allows(grant, classes, expires_at, request_id, now):
    """Add one temporary allow per class, ending at ``expires_at``. A class
    keeps one entry: an approval never shortens the allow it already has."""

    allows = live_temporary_allows(grant.temporary_allows, now)
    stamp = iso_timestamp(expires_at)
    kept = []
    for allow in allows:
        name = allow.get("class")
        if name in classes and allow.get("expiresAt", "") <= stamp:
            continue
        kept.append(allow)
    present = {allow.get("class") for allow in kept}
    added = [
        {"id": str(uuid4()), "class": name, "expiresAt": stamp, "requestId": request_id}
        for name in classes
        if name not in present
    ]
    grant.temporary_allows = [*kept, *added]
    return added


def write_expiry(grant, seconds, now):
    """When write access ends: after its own duration, never after the grant."""

    expires_at = now + timedelta(seconds=seconds)
    if grant.expires_at is not None and grant.expires_at < expires_at:
        expires_at = grant.expires_at
    return expires_at


def _overrides(request, app, environments, existing, access, member, view):
    """Listed whatever level was asked for, since the approver may raise it."""

    if (
        app is None
        or not environments
        or request.workflow_id is None
        or request.status != AgentRequest.PENDING
    ):
        return []
    covering = AgentConnectionEnvironment.objects.filter(
        environment__in=environments
    ).values("connection_id")
    grants = (
        app_grants(request.workflow)
        .filter(connection__app_id=app.id, connection_id__in=covering)
        .select_related("connection")
        .order_by("connection__name", "connection_id")
    )
    if existing is not None:
        grants = grants.exclude(connection_id=existing.id)
    found = []
    for grant in grants:
        connection = grant.connection
        restricted = {}
        for name in APP_CLASSES:
            effect = class_effect(connection.policy, name)
            if effect != "allow":
                restricted.setdefault(effect, []).append(name)
        if not restricted:
            continue
        covered = {
            str(value)
            for value in connection.app_environments.values_list(
                "environment_id", flat=True
            )
        }
        shared = [
            environment
            for environment in environments
            if str(environment.id) in covered
        ]
        seen = [
            environment for environment in shared if environment in view.environments
        ]
        found.extend(
            {
                "connectionId": str(connection.id),
                "name": (
                    view.connection_name(connection.name)
                    if view.app is not None
                    else WITHHELD_CONNECTION
                ),
                "effect": effect,
                "classes": restricted[effect],
                "environments": [
                    {
                        "id": str(environment.id),
                        "name": environment.name,
                        "envType": environment.env_type,
                    }
                    for environment in seen
                ],
                "hiddenEnvironmentCount": len(shared) - len(seen),
            }
            for effect in ("block", "ask")
            if effect in restricted
        )
    if found and not _may_read_connections(member):
        # Only as asked: such a viewer cannot approve, so cannot change the level.
        overridden = any(
            entry["effect"] == "block"
            or access == "read_write"
            or "read" in entry["classes"]
            for entry in found
        )
        return [dict(_WITHHELD_OVERRIDE)] if overridden else []
    return found


def write_access_ends(grant, now):
    """When each write class a grant allows for a time ends: with its latest
    temporary allow, never after the grant."""

    ends = {}
    for allow in live_temporary_allows(grant.temporary_allows, now):
        name, end = allow.get("class"), parse_datetime(allow["expiresAt"])
        if name not in WRITE_CLASSES:
            continue
        if grant.expires_at is not None and grant.expires_at < end:
            end = grant.expires_at
        if name not in ends or ends[name] < end:
            ends[name] = end
    return {name: ends[name] for name in WRITE_CLASSES if name in ends}


class AppAccess(ActionHandler):
    type = "agent_connection.app_access"
    kind = AgentRequest.SETUP
    takes_duration = True

    def validate(self, request, action, member):
        _members(
            action,
            required=("access",),
            optional=("appId", "appName", "environments", "environmentIds"),
        )
        if (action.get("appId") is None) == (action.get("appName") is None):
            raise ActionError("action must name the app by appId or by appName.")
        if (action.get("environments") is None) == (
            action.get("environmentIds") is None
        ):
            raise ActionError(
                "action must list environments by name (environments) or by id "
                "(environmentIds)."
            )
        if not isinstance(action["access"], str) or action["access"] not in ACCESS_LEVELS:
            raise ActionError("action.access must be read or read_write.")
        try:
            app = require_sse(
                resolve_app(
                    request.organisation_id,
                    app_id=action.get("appId"),
                    app_name=action.get("appName"),
                )
            )
            environments = resolve_environments(
                app,
                action.get("environments") or action.get("environmentIds"),
                names=action.get("environments") is not None,
            )
        except AppAccessError as exc:
            raise _app_error(exc) from exc
        checked = {
            "type": self.type,
            "version": action["version"],
            "appId": str(app.id),
            "environmentIds": [str(environment.id) for environment in environments],
            "access": action["access"],
        }
        if not request._state.adding:
            # A reviewer may narrow what was asked for, never widen it.
            asked = request.action or {}
            if checked["appId"] != asked.get("appId") or not set(
                checked["environmentIds"]
            ) <= set(asked.get("environmentIds") or []):
                raise ActionError(
                    "An approval may only narrow the environments that were "
                    "asked for, in the same app."
                )
        _refuse_credential_text(checked)
        if request._state.adding:
            request.service_type = APP_SERVICE_TYPE
            request.credential_provider = APP_SERVICE_TYPE
            request.credential_name = app.name[:_MAX_DISPLAY_NAME_LENGTH]
        return checked

    def _target(self, request, action):
        from api.models import App, Environment

        app = App.objects.filter(
            id=action.get("appId"), organisation_id=request.organisation_id
        ).first()
        environments = list(
            Environment.objects.filter(
                app=app, id__in=action.get("environmentIds") or []
            ).order_by("index", "name")
        ) if app else []
        return app, environments

    def asset(self, request, action):
        return self._target(request, action)

    def describe(self, request, action, member, view=None):
        app, environments = self._target(request, action)
        existing = (
            reusable_connection(request.organisation_id, app, environments)
            if app is not None and environments
            else None
        )
        if view is None:
            view = AppView(app=app, environments=tuple(environments))
        if app is not None and view.app is None:
            # The member cannot access the app: say what is asked, not where.
            title = f"{_level_title(action['access'])} secrets in {WITHHELD_APP}"
        else:
            title = (
                f"{_level_title(action['access'])} secrets in "
                f"{view.app_label() if app else 'an app'} "
                f"({view.environments_label()})"
            )
        return {
            "type": self.type,
            "title": fit_title(title),
            "requiresSecret": False,
            # The Connection approval would reuse, whose rules then apply.
            "current": (
                None
                if existing is None
                else {
                    "connectionId": str(existing.id),
                    "name": view.connection_name(existing.name),
                    "policy": full_policy(existing.policy),
                }
            ),
            "requested": {
                "app": (
                    None
                    if view.app is None
                    else {
                        "id": str(view.app.id),
                        "name": view.app.name,
                        "sseEnabled": view.app.sse_enabled,
                    }
                ),
                "appRestricted": view.app_restricted,
                "environments": [
                    {
                        "id": str(environment.id),
                        "name": environment.name,
                        "envType": environment.env_type,
                    }
                    for environment in view.environments
                ],
                "hiddenEnvironmentCount": view.hidden_environment_count,
                "access": action["access"],
                "durationSeconds": request.duration_seconds,
            },
            "overrides": _overrides(
                request, app, environments, existing, action["access"], member, view
            ),
        }

    def _write_seconds(self, request, value):
        if value is None:
            value = request.duration_seconds
        if value is None:
            value = AgentOrganisationSettings.for_organisation(
                request.organisation_id
            ).default_request_duration_seconds
        maximum = AgentOrganisationSettings.for_organisation(
            request.organisation_id
        ).max_request_duration_seconds
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not MIN_DURATION_SECONDS <= value <= maximum
        ):
            raise ActionError(
                f"inputs.writeDurationSeconds must be between "
                f"{MIN_DURATION_SECONDS} and {maximum}.",
                code="invalid_duration",
            )
        return value

    def _file_unseen(self, request, member):
        """File a request for the environments the approver cannot access, and return it.

        None when they can access them all; the rest are not asked for again.
        """

        app, asked = self._target(request, request.action)
        if app is None:
            return None
        seen = asset_visibility(member).app_view(app, asked).environments
        unseen = [environment for environment in asked if environment not in seen]
        if not unseen:
            return None
        draft = AgentRequest(
            organisation=request.organisation,
            workflow=request.workflow,
            kind=self.kind,
            duration_seconds=request.duration_seconds,
        )
        try:
            checked = self.validate(
                draft,
                {
                    "type": self.type,
                    "version": request.action["version"],
                    "appId": str(app.id),
                    "environmentIds": [str(environment.id) for environment in unseen],
                    "access": request.action["access"],
                },
                None,
            )
        except ActionError:
            # What is left can no longer be asked for, so nothing is filed.
            # The reason would name what the approver cannot see.
            return None
        return file_action_request(
            draft,
            workflow=request.workflow,
            # Its own title and no text: what the Agent wrote for the whole
            # request can name the environments this one leaves out.
            title=self.describe(draft, checked, None)["title"],
            action=checked,
            markdown="",
            # A request is approved once, under its row lock, so this is
            # filed once.
            dedup_key=f"follow-on-{request.id}",
            related_request=request,
            now=timezone.now(),
        )

    def check_approver(self, request, member):
        # Approving as asked: every environment, at the access asked for.
        _require(member, "read")
        action = request.action
        app, environments = self._target(request, action)
        if app is None or len(environments) != len(action.get("environmentIds") or []):
            raise ActionError("The app or its environments changed; start a new request")
        writes = action.get("access") == "read_write"
        try:
            require_member_can_release(
                member,
                app,
                environments,
                released_classes(DEFAULT_POLICY, WRITE_CLASSES if writes else ()),
            )
        except AppAccessError as exc:
            raise _app_error(exc) from exc
        if reusable_connection(request.organisation_id, app, environments) is None:
            _require(member, "create")

    def out_of_date(self, request):
        app, _ = self._target(request, request.action)
        return app is not None and _removed_since(request, connection__app_id=app.id)

    def apply(self, request, action, member, inputs):
        _require(member, "read")
        seconds, expires_at, inputs = _granted_access(request, inputs)
        unknown = sorted(set(inputs) - {"writeDurationSeconds"})
        if unknown:
            raise ActionError(f"inputs.{unknown[0]} is not accepted for this action.")
        writes = action["access"] == "read_write"
        if not writes and inputs.get("writeDurationSeconds") is not None:
            raise ActionError(
                "inputs.writeDurationSeconds applies only to read_write access."
            )
        write_seconds = (
            self._write_seconds(request, inputs.get("writeDurationSeconds"))
            if writes
            else None
        )
        app, environments = self._target(request, action)
        if app is None or len(environments) != len(action["environmentIds"]):
            raise ActionError("The app or its environments changed; start a new request")
        connection = reusable_connection(
            request.organisation_id, app, environments, lock=True
        )
        # Any of the app's Connections counts: the access taken away was to
        # this app's secrets.
        _refuse_removed_since(request, connection, connection__app_id=app.id)
        temporary = set(WRITE_CLASSES if writes else ())
        held = connection and (
            AgentWorkflowGrant.objects.active()
            .filter(workflow=request.workflow, connection=connection)
            .first()
        )
        if (
            held
            and held.expires_at is not None
            and (expires_at is None or expires_at > held.expires_at)
        ):
            # Extending the grant extends any temporary allow it still has, so
            # the approver must be able to give those classes too.
            temporary.update(
                allow.get("class")
                for allow in live_temporary_allows(
                    held.temporary_allows, timezone.now()
                )
            )
        try:
            require_member_can_release(
                member, app, environments, released_classes(DEFAULT_POLICY, temporary)
            )
        except AppAccessError as exc:
            raise _app_error(exc) from exc
        if connection is None:
            _require(member, "create")
            connection = AgentConnection(
                organisation=request.organisation,
                name=connection_name(app, environments),
                service_type=APP_SERVICE_TYPE,
                app=app,
                state=AgentConnection.ACTIVE,
                policy=DEFAULT_POLICY,
                created_by=member,
                updated_by=member,
            )
            with _connection_errors():
                connection.full_clean()
                connection.save()
            set_connection_environments(connection, environments)
        with _connection_errors():
            grant, _ = grant_connection_access(
                request.workflow,
                connection,
                member,
                expires_at=expires_at,
                extend=True,
            )
        applied = {
            **action,
            "accessRecord": access_record(request, seconds, grant.expires_at),
        }
        if writes:
            now = timezone.now()
            write_until = write_expiry(grant, write_seconds, now)
            merge_temporary_allows(
                grant, WRITE_CLASSES, write_until, str(request.id), now
            )
            grant.save(update_fields=["temporary_allows", "updated_at"])
            # A class keeps a longer allow it already had, so each is reported
            # as it stands, and the whole as the last of them.
            ends = write_access_ends(grant, now)
            applied["writeAccess"] = {
                "grantedDurationSeconds": write_seconds,
                "expiresAt": iso_timestamp(max(ends.values(), default=write_until)),
                "expiresAtByClass": {
                    name: iso_timestamp(end) for name, end in ends.items()
                },
            }
        _refresh_after_commit(request.workflow_id)
        request.connection = connection
        request.grant = grant
        request.credential_name = connection.name[:_MAX_DISPLAY_NAME_LENGTH]
        references = _references(connection.id, grant.id)
        follow_on = self._file_unseen(request, member)
        if follow_on is not None:
            references["follow_on_request_id"] = str(follow_on.id)
        return AppliedAction(
            action=applied,
            runtime_action="retry",
            references=references,
        )


register(AppAccess())
