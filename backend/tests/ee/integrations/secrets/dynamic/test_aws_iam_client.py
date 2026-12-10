"""How dynamic secrets reach IAM with a stored credential. STS and IAM are
mocked: nothing here calls AWS."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ee.integrations.secrets.dynamic.aws import utils

ROLE_ARN = "arn:aws:iam::123456789012:role/phase-dynamic-secrets"


def _secret(provider):
    return SimpleNamespace(
        authentication=SimpleNamespace(provider=provider, credentials={})
    )


@patch.object(utils, "boto3")
@patch.object(utils, "assume_role")
@patch.object(utils, "get_aws_assume_role_credentials")
def test_iam_client_assumes_the_stored_role_with_its_external_id(
    read_stored_role, assume_role, boto3
):
    secret = _secret("aws_assume_role")
    read_stored_role.return_value = {
        "role_arn": ROLE_ARN,
        "region": "eu-west-1",
        "external_id": "stored-external-id",
    }
    assume_role.return_value = {
        "Credentials": {
            "AccessKeyId": "ASIAEXAMPLE",
            "SecretAccessKey": "secret",
            "SessionToken": "token",
        }
    }

    iam_client, _ = utils.get_iam_client(secret)

    read_stored_role.assert_called_once_with(secret.authentication)
    assume_role.assert_called_once_with(
        ROLE_ARN, "stored-external-id", "phase-dynamic-secret-session", "us-east-1"
    )
    boto3.client.assert_called_once_with(
        service_name="iam",
        region_name="eu-west-1",
        aws_access_key_id="ASIAEXAMPLE",
        aws_secret_access_key="secret",
        aws_session_token="token",
    )
    assert iam_client is boto3.client.return_value


@patch.object(utils, "boto3")
@patch.object(utils, "assume_role")
@patch.object(utils, "get_aws_access_key_credentials")
def test_iam_client_with_access_keys_does_not_assume_a_role(
    read_access_keys, assume_role, boto3
):
    read_access_keys.return_value = {
        "access_key_id": "AKIAEXAMPLE",
        "secret_access_key": "secret",
        "region": "eu-west-1",
    }

    utils.get_iam_client(_secret("aws"))

    assume_role.assert_not_called()
    boto3.client.assert_called_once_with(
        service_name="iam",
        region_name="eu-west-1",
        aws_access_key_id="AKIAEXAMPLE",
        aws_secret_access_key="secret",
    )
