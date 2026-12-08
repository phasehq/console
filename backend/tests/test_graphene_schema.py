"""Schema-shape guards for security-sensitive API contracts."""

from graphql import GraphQLList, GraphQLNonNull

from backend.schema import schema


def test_provider_credentials_field_is_nullable():
    """resolve_credentials returns None for users without
    IntegrationCredentials read — the field must stay nullable, or the
    withholding becomes a hard GraphQL error that nulls the surrounding
    payload."""
    field = schema.graphql_schema.type_map["ProviderCredentialsType"].fields[
        "credentials"
    ]
    assert not isinstance(field.type, GraphQLNonNull)


def test_provider_non_sensitive_credentials_is_a_required_list():
    field = schema.graphql_schema.type_map["ProviderType"].fields[
        "nonSensitiveCredentials"
    ]

    assert isinstance(field.type, GraphQLNonNull)
    assert isinstance(field.type.of_type, GraphQLList)
    assert isinstance(field.type.of_type.of_type, GraphQLNonNull)


def test_create_environment_key_mutation_is_not_exposed():
    """The legacy mutation granted environment access without authorisation.

    Environment grants must go through the permission-checked member-scope
    mutations instead.
    """
    mutation_fields = schema.graphql_schema.mutation_type.fields

    assert "createEnvironmentKey" not in mutation_fields


def test_billing_issue_invoice_url_is_nullable():
    """resolve_organisation_billing_issue withholds invoiceUrl from members who
    can't update billing — the field must stay nullable."""
    field = schema.graphql_schema.type_map["OrganisationBillingIssueType"].fields[
        "invoiceUrl"
    ]
    assert not isinstance(field.type, GraphQLNonNull)
