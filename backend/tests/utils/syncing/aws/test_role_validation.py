"""The checks Phase makes on an IAM role before it stores it. STS is a fake
here: nothing in this file calls AWS."""

from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from api.utils.syncing.aws import auth

ROLE_ARN = "arn:aws:iam::123456789012:role/phase-integration"
EXTERNAL_ID = "0f3c9a1e5b7d4c2a8e6f1b3d5a7c9e0f"
ASSUMED_ROLE_ARN = (
    "arn:aws:sts::123456789012:assumed-role/phase-integration/phase-validation-session"
)
STS_DENIAL_TEXT = (
    "User: arn:aws:sts::111111111111:assumed-role/instance/i-0abc is not "
    "authorized to perform: sts:AssumeRole on resource: " + ROLE_ARN
)


def _sts_error(code, message="boom"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "AssumeRole")


def _role(accepts):
    """A fake STS client for a role whose trust policy lets Phase in when
    accepts(external_id) is true."""
    client = MagicMock()

    def assume_role(**params):
        if accepts(params.get("ExternalId")):
            return {"AssumedRoleUser": {"Arn": ASSUMED_ROLE_ARN}}
        raise _sts_error("AccessDenied", STS_DENIAL_TEXT)

    client.assume_role.side_effect = assume_role
    return client


def _external_ids_sent(client):
    return [call.kwargs.get("ExternalId") for call in client.assume_role.call_args_list]


@pytest.fixture
def get_sts_client():
    with patch.object(auth, "get_sts_client") as get_sts_client:
        yield get_sts_client


@pytest.fixture
def use_sts(get_sts_client):
    def use(client):
        get_sts_client.return_value = client
        return client

    return use


@pytest.fixture
def settings_app_host(monkeypatch):
    return lambda app_host: monkeypatch.setattr(auth.settings, "APP_HOST", app_host)


@pytest.fixture
def enforced():
    with patch.object(auth, "external_id_is_enforced", return_value=True):
        yield


@pytest.fixture
def not_enforced():
    with patch.object(auth, "external_id_is_enforced", return_value=False):
        yield


def test_role_that_requires_the_external_id_passes(use_sts):
    client = use_sts(_role(lambda external_id: external_id == EXTERNAL_ID))

    assert auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID, "eu-west-1") == ASSUMED_ROLE_ARN

    with_id, without_id, made_up_id = _external_ids_sent(client)
    assert with_id == EXTERNAL_ID
    assert without_id is None
    # Shaped like a generated ID, so a trust policy can't tell it by its form.
    assert auth.EXTERNAL_ID_PATTERN.fullmatch(made_up_id)
    assert made_up_id != EXTERNAL_ID


@pytest.mark.parametrize(
    "accepts",
    [
        pytest.param(lambda external_id: True, id="no-condition"),
        pytest.param(lambda external_id: external_id is not None, id="any-id-will-do"),
        pytest.param(
            lambda external_id: external_id in (None, EXTERNAL_ID),
            id="id-not-required",
        ),
    ],
)
def test_role_that_does_not_require_the_external_id_is_refused(use_sts, accepts):
    use_sts(_role(accepts))

    with pytest.raises(auth.AssumeRoleError) as error:
        auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID)

    assert str(error.value) == auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE


def test_role_phase_cannot_assume_is_refused(use_sts):
    client = use_sts(_role(lambda external_id: False))

    with pytest.raises(auth.AssumeRoleError) as error:
        auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID)

    assert str(error.value) == auth.ROLE_NOT_ASSUMABLE_MESSAGE
    assert _external_ids_sent(client) == [EXTERNAL_ID]


@pytest.mark.parametrize(
    "failing_call",
    [
        pytest.param(0, id="with-the-id"),
        pytest.param(1, id="without-an-id"),
        pytest.param(2, id="with-a-made-up-id"),
    ],
)
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(_sts_error("Throttling"), id="throttled"),
        pytest.param(_sts_error("RegionDisabledException"), id="region-disabled"),
        pytest.param(_sts_error("ExpiredToken"), id="expired-token"),
        pytest.param(
            EndpointConnectionError(endpoint_url="https://sts.amazonaws.com"),
            id="unreachable",
        ),
    ],
)
def test_only_access_denied_counts_as_a_refusal(use_sts, failing_call, failure):
    """Any other answer says nothing about the trust policy, so the check
    fails closed on whichever call it happens to."""
    answers = [
        {"AssumedRoleUser": {"Arn": ASSUMED_ROLE_ARN}},
        _sts_error("AccessDenied"),
        _sts_error("AccessDenied"),
    ]
    answers[failing_call] = failure
    client = use_sts(MagicMock())
    client.assume_role.side_effect = answers

    with pytest.raises(auth.AssumeRoleError) as error:
        auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID)

    assert str(error.value) == auth.ROLE_CHECK_FAILED_MESSAGE


@pytest.mark.parametrize(
    "role_arn",
    [
        "",
        None,
        "phase-integration",
        "arn:aws:iam::123456789012:user/someone",
        "arn:aws:iam::1234:role/short-account",
        "arn:aws:iam::123456789012:role/has space",
        "arn:aws:iam::123456789012:role/path/name!",
        "arn:aws:iam::123456789012:role/" + "n" * 65,
    ],
)
def test_malformed_role_arn_is_refused_without_calling_sts(use_sts, role_arn):
    """IAM's own rules: a name of [\\w+=,.@-], after an optional path."""
    client = use_sts(MagicMock())

    with pytest.raises(auth.AssumeRoleError) as error:
        auth.verify_assume_role(role_arn, EXTERNAL_ID)

    assert str(error.value) == auth.INVALID_ROLE_ARN_MESSAGE
    client.assume_role.assert_not_called()


def test_validation_sessions_are_as_short_as_sts_allows(use_sts):
    client = use_sts(_role(lambda external_id: external_id == EXTERNAL_ID))

    auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID)

    assert client.assume_role.call_count == 3
    for call in client.assume_role.call_args_list:
        assert call.kwargs["RoleArn"] == ROLE_ARN
        assert call.kwargs["RoleSessionName"] == "phase-validation-session"
        assert call.kwargs["DurationSeconds"] == 900


def test_validation_does_not_keep_a_web_request_waiting(use_sts, get_sts_client):
    use_sts(_role(lambda external_id: external_id == EXTERNAL_ID))

    auth.verify_assume_role(ROLE_ARN, EXTERNAL_ID, "eu-west-1")

    for call in get_sts_client.call_args_list:
        assert call.args == ("eu-west-1",)
        config = call.kwargs["config"]
        assert config.connect_timeout == 5
        assert config.read_timeout == 10
        assert config.retries == {"total_max_attempts": 1}


def test_role_requires_external_id_stops_at_the_first_open_door(use_sts):
    client = use_sts(_role(lambda external_id: True))

    assert auth.role_requires_external_id(ROLE_ARN) is False
    assert _external_ids_sent(client) == [None]


@patch.object(auth, "validate_aws_assume_role_auth", return_value={"valid": True})
def test_validation_result_for_a_good_role(_, use_sts):
    use_sts(_role(lambda external_id: external_id == EXTERNAL_ID))

    result = auth.validate_aws_assume_role_credentials(ROLE_ARN, None, EXTERNAL_ID)

    assert result == {
        "valid": True,
        "message": "Successfully validated AssumeRole credentials",
        "assumed_role_arn": ASSUMED_ROLE_ARN,
    }


@patch.object(auth, "validate_aws_assume_role_auth", return_value={"valid": True})
@pytest.mark.parametrize(
    ("accepts", "message"),
    [
        (lambda external_id: False, auth.ROLE_NOT_ASSUMABLE_MESSAGE),
        (lambda external_id: True, auth.EXTERNAL_ID_NOT_REQUIRED_MESSAGE),
    ],
)
def test_validation_result_never_carries_what_sts_said(
    _, use_sts, enforced, accepts, message
):
    use_sts(_role(accepts))

    result = auth.validate_aws_assume_role_credentials(ROLE_ARN, None, EXTERNAL_ID)

    assert result == {"valid": False, "message": message}


@patch.object(auth, "validate_aws_assume_role_auth", return_value={"valid": True})
def test_validation_only_warns_where_the_external_id_is_not_enforced(
    _, use_sts, not_enforced
):
    use_sts(_role(lambda external_id: True))

    result = auth.validate_aws_assume_role_credentials(ROLE_ARN, None, EXTERNAL_ID)

    assert result == {
        "valid": True,
        "message": "Successfully validated AssumeRole credentials",
        "assumed_role_arn": ASSUMED_ROLE_ARN,
        "warning": auth.EXTERNAL_ID_NOT_REQUIRED_WARNING,
    }


@patch.object(auth, "validate_aws_assume_role_auth", return_value={"valid": True})
def test_validation_still_fails_for_an_unusable_role_where_not_enforced(
    _, use_sts, not_enforced
):
    use_sts(_role(lambda external_id: False))

    result = auth.validate_aws_assume_role_credentials(ROLE_ARN, None, EXTERNAL_ID)

    assert result == {"valid": False, "message": auth.ROLE_NOT_ASSUMABLE_MESSAGE}


@pytest.mark.parametrize(("app_host", "enforced"), [("cloud", True), ("self", False)])
def test_the_external_id_is_enforced_on_phase_cloud(settings_app_host, app_host, enforced):
    settings_app_host(app_host)

    assert auth.external_id_is_enforced() is enforced


@patch.object(
    auth,
    "validate_aws_assume_role_auth",
    return_value={
        "valid": False,
        "message": "AWS credential validation failed: " + STS_DENIAL_TEXT,
        "error": STS_DENIAL_TEXT,
    },
)
def test_validation_result_when_this_instance_has_no_aws_identity(_, use_sts):
    client = use_sts(MagicMock())

    result = auth.validate_aws_assume_role_credentials(ROLE_ARN, None, EXTERNAL_ID)

    assert result == {
        "valid": False,
        "message": auth.NO_INTEGRATION_CREDENTIALS_MESSAGE,
    }
    client.assume_role.assert_not_called()


@patch("api.utils.syncing.aws.auth.boto3.client")
@patch("api.utils.syncing.aws.auth.get_secret", return_value=None)
def test_assume_role_leaves_out_an_empty_external_id(_, boto_client):
    auth.assume_role(ROLE_ARN, "", "phase-sync-session", "eu-west-1")

    boto_client.assert_called_once_with("sts", region_name="eu-west-1")
    boto_client.return_value.assume_role.assert_called_once_with(
        RoleArn=ROLE_ARN, RoleSessionName="phase-sync-session"
    )


@pytest.mark.parametrize(
    "role_arn",
    [
        ROLE_ARN,
        "arn:aws:iam::123456789012:role/service/team-a/phase-integration",
        "arn:aws:iam::123456789012:role/odd!path~here/Phase_Role+=,.@-",
        "arn:aws-us-gov:iam::123456789012:role/phase-integration",
    ],
)
def test_role_arns_iam_allows_are_checked(use_sts, role_arn):
    client = use_sts(_role(lambda external_id: external_id == EXTERNAL_ID))

    assert auth.verify_assume_role(role_arn, EXTERNAL_ID) == ASSUMED_ROLE_ARN
    assert client.assume_role.call_args_list[0].kwargs["RoleArn"] == role_arn

