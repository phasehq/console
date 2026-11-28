from api.utils.crypto import decrypt_asymmetric

from api.utils.secrets import (
    SecretReferenceException,
    decrypt_secret_value,
    get_environment_keys,
    split_references,
)
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from .models import (
    App,
    CustomUser,
    Environment,
    EnvironmentKey,
    Lockbox,
    Organisation,
    OrganisationMember,
    OrganisationMemberInvite,
    Secret,
    ServiceAccount,
    ServiceAccountToken,
    UserToken,
    PersonalSecret,
)


def find_index_by_id(dictionaries, target_id):
    for index, dictionary in enumerate(dictionaries):
        if dictionary.get("id") == target_id:
            return index
    return -1


def _require_account(context):
    # Referenced secrets are access-checked against this account.
    account = context.get("account")
    if not account:
        raise PermissionDenied("Could not verify access to referenced secrets.")
    return account


class CustomUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = [
            "userId",
            "username",
            "email",
            "password",
        ]

    def create(self, validated_data):
        user = CustomUser.objects.create_user(
            validated_data["username"],
            validated_data["email"],
            validated_data["password"],
        )

        return user


class OrganisationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organisation
        fields = ["id", "name"]

        def create(self, validated_data):
            return Organisation(**validated_data)


class OrganisationMemberSerializer(serializers.ModelSerializer):

    username = serializers.CharField(source="user.username", read_only=True)
    full_name = serializers.SerializerMethodField()
    email = serializers.EmailField(source="user.email", read_only=True)
    role = serializers.SerializerMethodField()

    class Meta:
        model = OrganisationMember
        fields = [
            "id",
            "username",
            "full_name",
            "email",
            "role",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_full_name(self, obj):
        social_acc = obj.user.socialaccount_set.first()
        if social_acc:
            name = social_acc.extra_data.get("name")
            if name:
                return name
        if obj.user.full_name:
            return obj.user.full_name
        return None

    def get_role(self, obj):
        r = getattr(obj, "role", None)
        if not r:
            return None
        return {"id": r.id, "name": r.name}


class OrganisationMemberInviteSerializer(serializers.ModelSerializer):

    role = serializers.SerializerMethodField()
    invited_by = serializers.SerializerMethodField()

    class Meta:
        model = OrganisationMemberInvite
        fields = [
            "id",
            "invitee_email",
            "role",
            "invited_by",
            "created_at",
            "expires_at",
            "valid",
        ]
        read_only_fields = fields

    def get_role(self, obj):
        if not obj.role:
            return None
        return {"id": str(obj.role.id), "name": obj.role.name}

    def get_invited_by(self, obj):
        if obj.invited_by:
            return {"type": "member", "email": obj.invited_by.user.email}
        if obj.invited_by_service_account:
            return {"type": "service_account", "name": obj.invited_by_service_account.name}
        return None


class ServiceAccountSerializer(serializers.ModelSerializer):

    role = serializers.SerializerMethodField()

    class Meta:
        model = ServiceAccount
        fields = [
            "id",
            "name",
            "role",
        ]
        read_only_fields = fields

    def get_role(self, obj):
        if not obj.role:
            return None
        return {
            "id": obj.role.id,
            "name": obj.role.name,
        }


class PersonalSecretSerializer(serializers.ModelSerializer):
    value = serializers.SerializerMethodField()

    class Meta:
        model = PersonalSecret
        exclude = ["secret", "user", "deleted_at"]

    def get_value(self, obj):
        if self.context.get("sse"):
            secret_obj = obj.secret
            secret_obj.value = obj.value

            account = _require_account(self.context)
            crypto_context = self.context.get("crypto_context")
            context_cache = self.context.get("context_cache")

            # Pass account so references inside a personal override enforce the
            # caller's access to the referenced environment (same as the parent
            # SecretSerializer), rather than resolving unconditionally.
            value = decrypt_secret_value(
                secret_obj,
                account=account,
                crypto_context=crypto_context,
                context_cache=context_cache,
            )
            return value
        return obj.value


class SecretSerializer(serializers.ModelSerializer):
    key = serializers.SerializerMethodField()
    value = serializers.SerializerMethodField()
    comment = serializers.SerializerMethodField()
    tags = serializers.SerializerMethodField()
    override = serializers.SerializerMethodField()
    type = serializers.SerializerMethodField()
    lifecycle = serializers.SerializerMethodField()

    class Meta:
        model = Secret
        exclude = ["deleted_at", "rotating_secret", "rotating_output_id"]

    def get_key(self, obj):
        if self.context.get("sse"):
            crypto_context = self.context.get("crypto_context")
            if crypto_context:
                _, env_pubkey, env_privkey = crypto_context
            else:
                env_pubkey, env_privkey = get_environment_keys(obj.environment.id)

            key = decrypt_asymmetric(obj.key, env_privkey, env_pubkey)
            return key
        return obj.key

    def get_value(self, obj):
        if self.context.get("sse"):
            if self.context.get("hide_values"):
                return None
            account = _require_account(self.context)
            crypto_context = self.context.get("crypto_context")
            context_cache = self.context.get("context_cache")

            if self.context.get("raw"):
                # As stored: a reference stays ``${...}`` and reaches nothing.
                if crypto_context:
                    _, env_pubkey, env_privkey = crypto_context
                else:
                    env_pubkey, env_privkey = get_environment_keys(obj.environment.id)
                return decrypt_asymmetric(obj.value, env_privkey, env_pubkey)

            try:
                value = decrypt_secret_value(
                    obj,
                    require_resolved_references=False,
                    account=account,
                    crypto_context=crypto_context,
                    context_cache=context_cache,
                )
                return value
            except SecretReferenceException as e:
                raise PermissionDenied(str(e))
        return obj.value

    def get_comment(self, obj):
        if self.context.get("sse"):
            if self.context.get("hide_values"):
                return None
            crypto_context = self.context.get("crypto_context")
            if crypto_context:
                _, env_pubkey, env_privkey = crypto_context
            else:
                env_pubkey, env_privkey = get_environment_keys(obj.environment.id)

            if obj.comment:
                comment = decrypt_asymmetric(obj.comment, env_privkey, env_pubkey)
                return comment
            return ""
        return obj.comment

    def get_tags(self, obj):
        return [tag.name for tag in obj.tags.all()]

    def get_override(self, obj):
        org_member = self.context.get("org_member")
        if org_member:
            try:
                personal_secret = PersonalSecret.objects.get(
                    secret=obj, user=org_member
                )
                return PersonalSecretSerializer(
                    personal_secret,
                    context={
                        "sse": self.context.get("sse"),
                        "account": self.context.get("account"),
                        "crypto_context": self.context.get("crypto_context"),
                        "context_cache": self.context.get("context_cache"),
                    },
                ).data
            except PersonalSecret.DoesNotExist:
                return None
        return None

    def get_type(self, obj):
        # To an Agent, a config value that is made from references is as
        # sensitive as what it points at. Config values are shown and handed
        # out in the clear, and are not kept from a model, so a config key
        # holding ``${DB_PASSWORD}`` would carry the password past both. The
        # value is still resolved; its type says to treat it as a secret.
        # Read as stored (``raw``), the reference text is all there is, and the
        # key keeps its own type.
        if (
            obj.type == "config"
            and self.context.get("agent")
            and not self.context.get("raw")
            and not self.context.get("hide_values")
            and self._holds_references(obj)
        ):
            return "secret"
        return obj.type

    def _holds_references(self, obj):
        crypto_context = self.context.get("crypto_context")
        if crypto_context:
            _, env_pubkey, env_privkey = crypto_context
        else:
            env_pubkey, env_privkey = get_environment_keys(obj.environment.id)
        stored = decrypt_asymmetric(obj.value, env_privkey, env_pubkey)
        cross_app, cross_env, has_local = split_references(stored)
        return bool(cross_app or cross_env or has_local)

    def get_lifecycle(self, obj):
        return "rotating" if obj.rotating_secret_id is not None else "static"


class AppSerializer(serializers.ModelSerializer):
    class Meta:
        model = App
        fields = ["id", "name", "description", "sse_enabled", "created_at", "updated_at"]


class EnvironmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Environment
        fields = ["id", "name", "env_type", "index", "created_at", "updated_at"]


class EnvironmentKeySerializer(serializers.ModelSerializer):
    environment = EnvironmentSerializer()

    class Meta:
        model = EnvironmentKey
        fields = "__all__"


class UserTokenSerializer(serializers.ModelSerializer):
    apps = EnvironmentKeySerializer(many=True, read_only=True)

    # New field 'userId'
    user_id = serializers.UUIDField(source="user.id", read_only=True)

    # New field 'offline_enabled' with default value False
    offline_enabled = serializers.BooleanField(default=False, read_only=True)

    organisation = OrganisationSerializer(source="user.organisation", read_only=True)

    class Meta:
        model = UserToken
        fields = [
            "wrapped_key_share",
            "user_id",
            "offline_enabled",
            "apps",
            "organisation",
        ]

    def to_representation(self, instance):
        representation = super().to_representation(instance)

        # Filter environment_keys to include only those associated with the same user
        user = instance.user

        if user is not None:
            environment_keys = EnvironmentKey.objects.filter(
                user=user,
                environment__deleted_at=None,
                environment__app__deleted_at=None,
                deleted_at__isnull=True,
            )
            apps = []
            for key in environment_keys:

                serializer = EnvironmentKeySerializer(key)
                index = find_index_by_id(apps, key.environment.app.id)

                app_data = {
                    "id": key.environment.app.id,
                    "name": key.environment.app.name,
                    "encryption": "E2E",
                }

                if key.environment.app.sse_enabled:
                    app_data["encryption"] = "SSE"

                if index == -1:
                    app_data["environment_keys"] = [serializer.data]
                    apps.append(app_data)
                else:
                    apps[index]["environment_keys"].append(serializer.data)

            representation["apps"] = apps

        return representation


class ServiceAccountTokenSerializer(serializers.ModelSerializer):
    apps = EnvironmentKeySerializer(many=True, read_only=True)

    # New field 'userId'
    account_id = serializers.UUIDField(source="service_account.id", read_only=True)

    # New field 'offline_enabled' with default value False
    offline_enabled = serializers.BooleanField(default=False, read_only=True)

    organisation = OrganisationSerializer(
        source="service_account.organisation", read_only=True
    )

    class Meta:
        model = ServiceAccountToken
        fields = [
            "wrapped_key_share",
            "account_id",
            "offline_enabled",
            "apps",
            "organisation",
        ]

    def to_representation(self, instance):
        representation = super().to_representation(instance)

        # Filter environment_keys to include only those associated with the same user
        service_account = instance.service_account

        if service_account is not None:
            environment_keys = EnvironmentKey.objects.filter(
                service_account=service_account,
                environment__deleted_at=None,
                environment__app__deleted_at=None,
                deleted_at__isnull=True,
            )
            apps = []
            for key in environment_keys:

                serializer = EnvironmentKeySerializer(key)
                index = find_index_by_id(apps, key.environment.app.id)

                app_data = {
                    "id": key.environment.app.id,
                    "name": key.environment.app.name,
                    "encryption": "E2E",
                }

                if key.environment.app.sse_enabled:
                    app_data["encryption"] = "SSE"

                if index == -1:
                    app_data["environment_keys"] = [serializer.data]
                    apps.append(app_data)
                else:
                    apps[index]["environment_keys"].append(serializer.data)

            representation["apps"] = apps

        return representation


class LockboxSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lockbox
        fields = "__all__"


class LockboxMetadataSerializer(serializers.ModelSerializer):
    """
    Public, non-secret view of a Lockbox. Deliberately excludes `data` (the
    ciphertext) so that page loads, link unfurlers and email link scanners that
    hit GET never receive the payload — only the reveal endpoint returns it.
    """

    class Meta:
        model = Lockbox
        fields = ["id", "views", "allowed_views", "expires_at", "created_at"]
