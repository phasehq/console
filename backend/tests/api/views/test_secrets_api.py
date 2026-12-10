"""PublicSecretsView DELETE — env-scoping regression tests."""
import json
import uuid
import pytest
from unittest.mock import Mock, MagicMock, patch
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework import status
from rest_framework.exceptions import PermissionDenied

from api.models import Secret
from api.serializers import PersonalSecretSerializer, SecretSerializer
from api.views.secrets import E2EESecretsView, PublicSecretsView


@pytest.fixture(autouse=True)
def _patch_permission_helpers():
    """Bypass the RBAC + IP gates; these tests only cover env-scoping."""
    with patch("api.views.secrets.user_has_permission", return_value=True):
        yield


# ────────────────────────────────────────────────────────────────────
# Shared helpers
# ────────────────────────────────────────────────────────────────────


def _make_org():
    org = Mock()
    org.id = uuid.uuid4()
    org.plan = "PR"
    return org


def _make_app(org=None, sse_enabled=True):
    app = Mock()
    app.id = uuid.uuid4()
    app.sse_enabled = sse_enabled
    app.organisation = org or _make_org()
    return app


def _make_env(app=None):
    env = Mock()
    env.id = uuid.uuid4()
    env.name = "Development"
    env.env_type = "dev"
    env.app = app or _make_app()
    return env


def _make_user():
    user = Mock()
    user.userId = uuid.uuid4()
    user.id = user.userId
    user.is_authenticated = True
    user.is_active = True
    return user


def _make_org_member(user):
    om = Mock()
    om.id = uuid.uuid4()
    om.user = user
    om.deleted_at = None
    om.role = Mock()
    om.role.name = "Owner"
    return om


def _make_auth(env, user):
    return {
        "token": "Bearer User test_token",
        "auth_type": "User",
        "app": env.app,
        "environment": env,
        "org_member": _make_org_member(user),
        "service_account": None,
        "service_account_token": None,
    }


def _build_delete_request(env, body):
    factory = APIRequestFactory()
    user = _make_user()
    request = factory.delete(
        "/public/v1/secrets/", data=json.dumps(body), content_type="application/json"
    )
    force_authenticate(request, user=user, token=_make_auth(env, user))
    return request


# ════════════════════════════════════════════════════════════════════
# PublicSecretsView.delete — env-scoping regression
# ════════════════════════════════════════════════════════════════════


class TestPublicSecretsDeleteEnvScoping:

    @pytest.fixture(autouse=True)
    def setup(self, settings):
        self.view = PublicSecretsView.as_view()
        self.org = _make_org()
        self.app = _make_app(org=self.org, sse_enabled=True)
        self.env = _make_env(app=self.app)

    def _patch_secret_filter(self, returned_secrets):
        """Mock Secret.objects.filter(...).prefetch_related('tags') to
        return `returned_secrets`. The view always calls these in sequence."""
        qs = MagicMock()
        qs.prefetch_related.return_value = returned_secrets
        return patch("api.views.secrets.Secret.objects.filter", return_value=qs)

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_delete_cross_env_id_returns_404(self, _ip, _throttle, _audit):
        # Caller authenticated for env A submits a UUID owned by env B —
        # filter is env-scoped, so the queryset comes back empty.
        foreign_id = str(uuid.uuid4())
        with self._patch_secret_filter([]):  # nothing in this env matches
            request = _build_delete_request(self.env, {"secrets": [foreign_id]})
            response = self.view(request)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert foreign_id in json.loads(response.content)["error"]

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_delete_mixed_batch_rejected_atomically(self, _ip, _throttle, _audit):
        """If one id in the batch belongs to a different env, the whole
        batch must 404 — no partial deletion."""
        in_env_id = str(uuid.uuid4())
        cross_env_id = str(uuid.uuid4())

        in_env_secret = Mock()
        in_env_secret.id = in_env_id
        in_env_secret.save = Mock()

        with self._patch_secret_filter([in_env_secret]):
            request = _build_delete_request(
                self.env, {"secrets": [in_env_id, cross_env_id]}
            )
            response = self.view(request)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert cross_env_id in json.loads(response.content)["error"]
        # The in-env secret must NOT have been soft-deleted
        in_env_secret.save.assert_not_called()

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_delete_empty_secrets_list_returns_400(self, _ip, _throttle, _audit):
        request = _build_delete_request(self.env, {"secrets": []})
        response = self.view(request)
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_delete_in_env_secret_succeeds(self, _ip, _throttle, _audit):
        secret_id = str(uuid.uuid4())
        secret = Mock()
        secret.id = secret_id
        secret.rotating_secret_id = None
        secret.save = Mock()

        with self._patch_secret_filter([secret]):
            request = _build_delete_request(self.env, {"secrets": [secret_id]})
            response = self.view(request)

        assert response.status_code == status.HTTP_200_OK
        secret.save.assert_called_once()
        assert response.data["message"] == "Deleted 1 secret"

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_delete_filter_scoped_by_environment(self, _ip, _throttle, _audit):
        """The candidate-secrets queryset must filter by environment=env
        and deleted_at__isnull=True — pinning the contract."""
        secret_id = str(uuid.uuid4())
        with patch("api.views.secrets.Secret.objects.filter") as mock_filter:
            mock_filter.return_value.prefetch_related.return_value = []
            request = _build_delete_request(self.env, {"secrets": [secret_id]})
            self.view(request)

        # Find the call that fetched candidate secrets and assert env-scope.
        candidate_call = next(
            c for c in mock_filter.call_args_list
            if "id__in" in c.kwargs or (c.args and isinstance(c.args[0], list))
        )
        assert candidate_call.kwargs.get("environment") == self.env
        assert candidate_call.kwargs.get("deleted_at__isnull") is True


def _build_put_request(env, body):
    factory = APIRequestFactory()
    user = _make_user()
    request = factory.put(
        "/public/v1/secrets/", data=json.dumps(body), content_type="application/json"
    )
    force_authenticate(request, user=user, token=_make_auth(env, user))
    return request


# ════════════════════════════════════════════════════════════════════
# PublicSecretsView.put — bulk update must record override-less secrets
# ════════════════════════════════════════════════════════════════════


class TestPublicSecretsPutRecordsOverridelessUpdates:
    """Regression: a bulk PUT of a secret with no personal override must still
    be appended to `updated_secrets` — so it's returned, audit-logged, and the
    environment sync is triggered once. A prior indentation bug nested the
    append inside the `if override` branch, silently dropping these updates."""

    @pytest.fixture(autouse=True)
    def setup(self, settings):
        self.view = PublicSecretsView.as_view()
        self.org = _make_org()
        self.app = _make_app(org=self.org, sse_enabled=True)
        self.env = _make_env(app=self.app)

    @patch("api.views.secrets.SecretSerializer")
    @patch(
        "api.views.secrets.get_environment_crypto_context",
        return_value=(b"salt", b"pub", b"priv"),
    )
    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.encrypt_asymmetric", return_value="ph:v1:enc")
    @patch("api.views.secrets.get_environment_keys", return_value=(b"pub", b"priv"))
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_put_overrideless_secret_is_recorded_logged_and_triggers_sync(
        self, _ip, _throttle, _keys, _enc, mock_audit, _ctx, mock_serializer
    ):
        secret_id = str(uuid.uuid4())
        secret_obj = Mock()
        secret_obj.id = secret_id
        secret_obj.rotating_secret_id = None
        secret_obj.type = "secret"
        secret_obj.version = 1
        secret_obj.key = "ph:v1:k"
        secret_obj.key_digest = "digest"
        secret_obj.comment = "ph:v1:c"
        secret_obj.value = "ph:v1:v"
        secret_obj.save = Mock()

        mock_serializer.return_value.data = [{"id": secret_id, "value": "v2"}]

        with patch(
            "api.views.secrets.Secret.objects.get", return_value=secret_obj
        ):
            # No "override" key — the common CLI/SDK update.
            request = _build_put_request(
                self.env, {"secrets": [{"id": secret_id, "value": "v2"}]}
            )
            response = self.view(request)

        assert response.status_code == status.HTTP_200_OK
        # Written with per-secret triggering deferred...
        secret_obj.save.assert_called_once_with(trigger_sync=False)
        # ...the env sync fired exactly once afterwards (only happens if appended)...
        self.env.save.assert_called_once()
        # ...and the update was audit-logged in a non-empty batch.
        assert secret_obj in mock_audit.call_args.args[0]


class TestPublicSecretsPutRejectsBatchBeforeWriting:
    """Regression: a bulk PUT must not commit earlier secrets before it
    discovers a later one it has to reject. E2EESecretsView.put resolves every
    secret first for exactly this reason; PublicSecretsView.put saved as it
    iterated, and there is no transaction in this view, so an early return
    committed rather than rolled back."""

    @pytest.fixture(autouse=True)
    def setup(self, settings):
        self.view = PublicSecretsView.as_view()
        self.org = _make_org()
        self.app = _make_app(org=self.org, sse_enabled=True)
        self.env = _make_env(app=self.app)

    def _secret(self, sid, rotating=None, stype="secret"):
        obj = Mock()
        obj.id = sid
        obj.rotating_secret_id = rotating
        obj.type = stype
        obj.version = 1
        obj.key = "ph:v1:k"
        obj.key_digest = "digest"
        obj.comment = "ph:v1:c"
        obj.value = "ph:v1:v"
        obj.save = Mock()
        return obj

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.encrypt_asymmetric", return_value="ph:v1:enc")
    @patch("api.views.secrets.get_environment_keys", return_value=(b"pub", b"priv"))
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_rotating_secret_second_in_batch_writes_nothing(
        self, _ip, _throttle, _keys, _enc, mock_audit
    ):
        first = self._secret(str(uuid.uuid4()))
        rotating = self._secret(str(uuid.uuid4()), rotating=uuid.uuid4())

        with patch(
            "api.views.secrets.Secret.objects.get",
            side_effect=[first, rotating],
        ):
            request = _build_put_request(
                self.env,
                {"secrets": [{"id": first.id, "value": "v2"}, {"id": rotating.id}]},
            )
            response = self.view(request)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "Rotating secrets" in json.loads(response.content)["error"]
        first.save.assert_not_called()
        rotating.save.assert_not_called()
        self.env.save.assert_not_called()
        mock_audit.assert_not_called()

    @patch("api.views.secrets.log_secret_events_bulk")
    @patch("api.views.secrets.encrypt_asymmetric", return_value="ph:v1:enc")
    @patch("api.views.secrets.get_environment_keys", return_value=(b"pub", b"priv"))
    @patch("api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True)
    @patch("api.views.secrets.IsIPAllowed.has_permission", return_value=True)
    def test_unseal_attempt_second_in_batch_writes_nothing(
        self, _ip, _throttle, _keys, _enc, mock_audit
    ):
        first = self._secret(str(uuid.uuid4()))
        sealed = self._secret(str(uuid.uuid4()), stype="sealed")

        with patch(
            "api.views.secrets.Secret.objects.get",
            side_effect=[first, sealed],
        ):
            request = _build_put_request(
                self.env,
                {
                    "secrets": [
                        {"id": first.id, "value": "v2"},
                        {"id": sealed.id, "type": "secret"},
                    ]
                },
            )
            response = self.view(request)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "cannot be unsealed" in json.loads(response.content)["error"]
        first.save.assert_not_called()
        sealed.save.assert_not_called()
        self.env.save.assert_not_called()
        mock_audit.assert_not_called()



# ══════════════════════════════════════════════════════════════
# Legacy E2EESecretsView mutations — body IDs stay inside auth env
# ══════════════════════════════════════════════════════════════


def _make_legacy_auth(env, principal):
    user = _make_user()
    auth = {
        "token": f"Bearer {principal} test_token",
        "auth_type": principal,
        "app": env.app,
        "environment": env,
        "org_member": None,
        "service_account": None,
        "service_account_token": None,
    }
    if principal == "User":
        auth["org_member"] = _make_org_member(user)
    else:
        service_account = Mock()
        service_account.id = uuid.uuid4()
        auth["service_account"] = service_account
        auth["service_account_token"] = Mock(service_account=service_account)
    return user, auth


def _build_legacy_request(method, env, body, principal):
    factory = APIRequestFactory()
    user, auth = _make_legacy_auth(env, principal)
    request = getattr(factory, method)(
        "/secrets/", data=json.dumps(body), content_type="application/json"
    )
    force_authenticate(request, user=user, token=auth)
    return request


def _make_secret(secret_id, env):
    secret = Mock()
    secret.id = secret_id
    secret.environment = env
    secret.environment_id = env.id
    secret.rotating_secret_id = None
    secret.type = "secret"
    secret.version = 1
    secret.key = "ph:v1:key"
    secret.key_digest = "digest"
    secret.value = "ph:v1:value"
    secret.comment = "ph:v1:comment"
    secret.tags = Mock()
    secret.save = Mock()
    return secret


class _SecretResults(list):
    def exists(self):
        return bool(self)


@pytest.mark.parametrize("principal", ["User", "ServiceAccount"])
class TestE2EESecretsPutEnvScoping:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.env = _make_env()
        self.view = E2EESecretsView.as_view()

    def test_same_env_update_succeeds(self, principal):
        secret_id = str(uuid.uuid4())
        secret = _make_secret(secret_id, self.env)
        request = _build_legacy_request(
            "put", self.env, {"secrets": [{"id": secret_id}]}, principal
        )

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.check_for_duplicates_blind", return_value=False
        ), patch(
            "api.views.secrets.validate_encrypted_string", return_value=True
        ), patch(
            "api.views.secrets.Secret.objects.get", return_value=secret
        ) as get_secret, patch(
            "api.views.secrets.log_secret_events_bulk"
        ) as audit:
            response = self.view(request)

        assert response.status_code == status.HTTP_200_OK
        get_secret.assert_called_once_with(
            id=secret_id, environment=self.env, deleted_at__isnull=True
        )
        assert secret.environment is self.env
        secret.save.assert_called_once_with(trigger_sync=False)
        self.env.save.assert_called_once()
        assert audit.call_args.args[0] == [secret]

    def test_mixed_foreign_id_is_rejected_before_any_update(self, principal):
        local_id = str(uuid.uuid4())
        foreign_id = str(uuid.uuid4())
        local_secret = _make_secret(local_id, self.env)
        request = _build_legacy_request(
            "put",
            self.env,
            {"secrets": [{"id": local_id}, {"id": foreign_id}]},
            principal,
        )

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.check_for_duplicates_blind", return_value=False
        ) as duplicate_check, patch(
            "api.views.secrets.Secret.objects.get",
            side_effect=[local_secret, Secret.DoesNotExist],
        ) as get_secret, patch(
            "api.views.secrets.log_secret_events_bulk"
        ) as audit:
            response = self.view(request)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert foreign_id in json.loads(response.content)["error"]
        assert get_secret.call_args_list[-1].kwargs == {
            "id": foreign_id,
            "environment": self.env,
            "deleted_at__isnull": True,
        }
        local_secret.save.assert_not_called()
        local_secret.tags.set.assert_not_called()
        self.env.save.assert_not_called()
        audit.assert_not_called()
        duplicate_check.assert_not_called()

    def test_rotating_secret_is_rejected_before_any_update(self, principal):
        normal_id = str(uuid.uuid4())
        rotating_id = str(uuid.uuid4())
        normal_secret = _make_secret(normal_id, self.env)
        rotating_secret = _make_secret(rotating_id, self.env)
        rotating_secret.rotating_secret_id = uuid.uuid4()
        request = _build_legacy_request(
            "put",
            self.env,
            {"secrets": [{"id": normal_id}, {"id": rotating_id}]},
            principal,
        )

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.check_for_duplicates_blind", return_value=False
        ) as duplicate_check, patch(
            "api.views.secrets.Secret.objects.get",
            side_effect=[normal_secret, rotating_secret],
        ), patch(
            "api.views.secrets.log_secret_events_bulk"
        ) as audit:
            response = self.view(request)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "Rotating secrets" in json.loads(response.content)["error"]
        normal_secret.save.assert_not_called()
        rotating_secret.save.assert_not_called()
        self.env.save.assert_not_called()
        audit.assert_not_called()
        duplicate_check.assert_not_called()

    def test_missing_body_id_is_rejected_before_preflight(self, principal):
        request = _build_legacy_request(
            "put", self.env, {"secrets": [{"value": "ph:v1:value"}]}, principal
        )

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.check_for_duplicates_blind"
        ) as duplicate_check, patch(
            "api.views.secrets.Secret.objects.get"
        ) as get_secret:
            response = self.view(request)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert json.loads(response.content)["error"] == "Secret ID not provided"
        duplicate_check.assert_not_called()
        get_secret.assert_not_called()
        self.env.save.assert_not_called()


@pytest.mark.parametrize("principal", ["User", "ServiceAccount"])
class TestE2EESecretsDeleteEnvScoping:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.env = _make_env()
        self.view = E2EESecretsView.as_view()

    def _run_delete(self, principal, requested_ids, returned_secrets):
        request = _build_legacy_request(
            "delete", self.env, {"secrets": requested_ids}, principal
        )
        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.Secret.objects.filter"
        ) as secret_filter, patch(
            "api.views.secrets.log_secret_events_bulk"
        ) as audit:
            secret_filter.return_value.prefetch_related.return_value = _SecretResults(
                returned_secrets
            )
            response = self.view(request)
        return response, secret_filter, audit

    def test_same_env_delete_succeeds(self, principal):
        secret_id = str(uuid.uuid4())
        secret = _make_secret(secret_id, self.env)

        response, secret_filter, audit = self._run_delete(
            principal, [secret_id], [secret]
        )

        assert response.status_code == status.HTTP_200_OK
        secret_filter.assert_called_once_with(
            id__in=[secret_id],
            environment=self.env,
            deleted_at__isnull=True,
        )
        secret.save.assert_called_once_with(trigger_sync=False)
        self.env.save.assert_called_once()
        assert audit.call_args.args[0] == [secret]

    def test_foreign_ids_are_ignored_without_foreign_side_effects(self, principal):
        local_id = str(uuid.uuid4())
        foreign_id = str(uuid.uuid4())
        local_secret = _make_secret(local_id, self.env)
        foreign_secret = _make_secret(foreign_id, _make_env())

        response, secret_filter, audit = self._run_delete(
            principal, [local_id, foreign_id], [local_secret]
        )

        assert response.status_code == status.HTTP_200_OK
        secret_filter.assert_called_once_with(
            id__in=[local_id, foreign_id],
            environment=self.env,
            deleted_at__isnull=True,
        )
        local_secret.save.assert_called_once_with(trigger_sync=False)
        foreign_secret.save.assert_not_called()
        assert audit.call_args.args[0] == [local_secret]

    def test_foreign_only_delete_preserves_idempotent_200(self, principal):
        foreign_id = str(uuid.uuid4())

        response, secret_filter, audit = self._run_delete(
            principal, [foreign_id], []
        )

        assert response.status_code == status.HTTP_200_OK
        secret_filter.assert_called_once_with(
            id__in=[foreign_id],
            environment=self.env,
            deleted_at__isnull=True,
        )
        self.env.save.assert_not_called()
        audit.assert_not_called()


# ════════════════════════════════════════════════════════════════════
# PublicSecretsView — responses are serialized as the request principal
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("principal", ["User", "ServiceAccount"])
class TestPublicSecretsResponseAccount:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.env = _make_env()
        self.view = PublicSecretsView.as_view()

    def _run(self, method, principal, body=None):
        user, auth = _make_legacy_auth(self.env, principal)
        kwargs = {}
        if body is not None:
            kwargs = {"data": json.dumps(body), "content_type": "application/json"}
        request = getattr(APIRequestFactory(), method)("/public/v1/secrets/", **kwargs)
        force_authenticate(request, user=user, token=auth)

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.log_secret_events_bulk"
        ), patch(
            "api.views.secrets.get_environment_keys", return_value=(b"pub", b"priv")
        ), patch(
            "api.views.secrets.get_environment_crypto_context",
            return_value=(b"salt", b"pub", b"priv"),
        ), patch(
            "api.views.secrets.encrypt_asymmetric", return_value="ph:v1:enc"
        ), patch(
            "api.views.secrets.SecretSerializer"
        ) as serializer:
            serializer.return_value.data = []
            response = self.view(request)

        account = (
            auth["org_member"].user if principal == "User" else auth["service_account"]
        )
        return response, serializer, account

    def test_get(self, principal):
        with patch("api.views.secrets.Secret.objects.filter") as secret_filter:
            secret_filter.return_value.prefetch_related.return_value = []
            response, serializer, account = self._run("get", principal)

        assert response.status_code == status.HTTP_200_OK
        assert serializer.call_args.kwargs["context"]["account"] is account

    def test_post(self, principal):
        secret_model = MagicMock(SECRET_TYPE_CHOICES=Secret.SECRET_TYPE_CHOICES)
        with patch("api.views.secrets.Secret", secret_model), patch(
            "api.views.secrets.compute_key_digest", return_value="digest"
        ), patch("api.views.secrets.check_for_duplicates_blind", return_value=False):
            response, serializer, account = self._run(
                "post", principal, {"secrets": [{"key": "KEY", "value": "value"}]}
            )

        assert response.status_code == status.HTTP_200_OK
        secret_model.return_value.save.assert_called_once()
        assert serializer.call_args.kwargs["context"]["account"] is account

    def test_put(self, principal):
        secret_id = str(uuid.uuid4())
        secret = _make_secret(secret_id, self.env)
        with patch("api.views.secrets.Secret.objects.get", return_value=secret):
            response, serializer, account = self._run(
                "put", principal, {"secrets": [{"id": secret_id, "value": "value"}]}
            )

        assert response.status_code == status.HTTP_200_OK
        secret.save.assert_called_once_with(trigger_sync=False)
        assert serializer.call_args.kwargs["context"]["account"] is account


# ════════════════════════════════════════════════════════════════════
# Secret serializers — SSE values are resolved as the context account
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "serializer_class", [SecretSerializer, PersonalSecretSerializer]
)
class TestSecretSerializerAccount:
    def test_sse_value_requires_account(self, serializer_class):
        with patch("api.serializers.decrypt_secret_value") as decrypt:
            with pytest.raises(PermissionDenied):
                serializer_class(context={"sse": True}).get_value(MagicMock())
        decrypt.assert_not_called()

    def test_sse_value_is_resolved_as_account(self, serializer_class):
        account = Mock()
        with patch(
            "api.serializers.decrypt_secret_value", return_value="value"
        ) as decrypt:
            value = serializer_class(
                context={"sse": True, "account": account}
            ).get_value(MagicMock())

        assert value == "value"
        assert decrypt.call_args.kwargs["account"] is account

    def test_non_sse_value_is_returned_as_stored(self, serializer_class):
        obj = MagicMock(value="ph:v1:value")
        with patch("api.serializers.decrypt_secret_value") as decrypt:
            assert serializer_class(context={}).get_value(obj) == "ph:v1:value"
        decrypt.assert_not_called()


# ════════════════════════════════════════════════════════════════════
# Sealed secrets — REST callers read sealed values, so a value they send
# replaces the sealed one; leaving it out keeps it
# ════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("principal", ["User", "ServiceAccount"])
class TestSealedSecretOverwrite:
    @pytest.fixture(autouse=True)
    def setup(self):
        self.env = _make_env()
        self.secret = _make_secret(str(uuid.uuid4()), self.env)
        self.secret.type = "sealed"
        self.secret.value = "ph:v1:sealed"

    def _put(self, view, path, principal, fields):
        user, auth = _make_legacy_auth(self.env, principal)
        body = {"secrets": [{"id": self.secret.id, **fields}]}
        request = APIRequestFactory().put(
            path, data=json.dumps(body), content_type="application/json"
        )
        force_authenticate(request, user=user, token=auth)

        with patch(
            "api.views.secrets.IsIPAllowed.has_permission", return_value=True
        ), patch(
            "api.views.secrets.PlanBasedRateThrottle.allow_request", return_value=True
        ), patch(
            "api.views.secrets.check_for_duplicates_blind", return_value=False
        ), patch(
            "api.views.secrets.validate_encrypted_string", return_value=True
        ), patch(
            "api.views.secrets.get_environment_keys", return_value=(b"pub", b"priv")
        ), patch(
            "api.views.secrets.get_environment_crypto_context",
            return_value=(b"salt", b"pub", b"priv"),
        ), patch(
            "api.views.secrets.encrypt_asymmetric",
            side_effect=lambda plaintext, _key: f"ph:v1:enc({plaintext})",
        ), patch(
            "api.views.secrets.Secret.objects.get", return_value=self.secret
        ), patch(
            "api.views.secrets.log_secret_events_bulk"
        ) as audit, patch(
            "api.views.secrets.SecretSerializer"
        ) as serializer:
            serializer.return_value.data = []
            response = view(request)
        return response, audit

    def _assert_one_write(self, response, audit):
        assert response.status_code == status.HTTP_200_OK
        assert self.secret.type == "sealed"
        assert self.secret.version == 2
        self.secret.save.assert_called_once_with(trigger_sync=False)
        self.env.save.assert_called_once()
        assert audit.call_args.args[0] == [self.secret]

    def test_public_api_value_replaces_the_sealed_value(self, principal):
        response, audit = self._put(
            PublicSecretsView.as_view(),
            "/public/v1/secrets/",
            principal,
            {"value": "rotated"},
        )

        self._assert_one_write(response, audit)
        assert self.secret.value == "ph:v1:enc(rotated)"

    def test_public_api_edit_without_a_value_keeps_the_sealed_value(self, principal):
        response, audit = self._put(
            PublicSecretsView.as_view(),
            "/public/v1/secrets/",
            principal,
            {"comment": "note"},
        )

        self._assert_one_write(response, audit)
        assert self.secret.value == "ph:v1:sealed"
        assert self.secret.comment == "ph:v1:enc(note)"

    def test_e2ee_api_value_replaces_the_sealed_value(self, principal):
        response, audit = self._put(
            E2EESecretsView.as_view(),
            "/secrets/",
            principal,
            {"value": "ph:v1:rotated"},
        )

        self._assert_one_write(response, audit)
        assert self.secret.value == "ph:v1:rotated"

    def test_e2ee_api_edit_without_a_value_keeps_the_sealed_value(self, principal):
        response, audit = self._put(
            E2EESecretsView.as_view(),
            "/secrets/",
            principal,
            {"comment": "ph:v1:note"},
        )

        self._assert_one_write(response, audit)
        assert self.secret.value == "ph:v1:sealed"
        assert self.secret.comment == "ph:v1:note"

    @pytest.mark.parametrize(
        "view_class, path, value",
        [
            (PublicSecretsView, "/public/v1/secrets/", "rotated"),
            (E2EESecretsView, "/secrets/", "ph:v1:rotated"),
        ],
    )
    def test_a_new_value_cannot_unseal(self, principal, view_class, path, value):
        response, audit = self._put(
            view_class.as_view(), path, principal, {"value": value, "type": "secret"}
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "cannot be unsealed" in json.loads(response.content)["error"]
        assert self.secret.value == "ph:v1:sealed"
        self.secret.save.assert_not_called()
        audit.assert_not_called()
