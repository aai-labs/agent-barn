import uuid
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from fastapi_injector import Injected
from injector import inject
from jwt.exceptions import InvalidTokenError

from api.core.config import Config
from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.api_keys.service import ApiKeyService
from api.domains.auth.exceptions import (
    CredentialsException,
    EmailNotVerifiedException,
    ForbiddenException,
)
from api.domains.auth.models import CredentialClass, CurrentUserContext
from api.domains.auth.service import JWT_ENCODING_ALGORITHM
from api.domains.connected_apps.tokens import ACCESS_TOKEN_PREFIX, ConnectedAppTokenService
from api.domains.platform_admin.service import PlatformAdminService
from api.domains.users.organization_users.models import (
    OrganizationRole,
)
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.users.repository import UserRepository

API_KEY_PREFIX = "abk_"

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login",
    description="Session access JWT or user-owned Personal API Key (abk_...), sent as a Bearer credential.",
)


def get_organization_id(request: Request) -> uuid.UUID | None:
    """Resolve the active organization for the request.

    The active Organization is explicit. Platform routes do not resolve one, and
    Organization-scoped routes carry it in their URL.
    """
    path_value = request.path_params.get("organization_id")
    if path_value:
        try:
            return uuid.UUID(str(path_value))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid organization_id path parameter",
            )
    return None


def get_authenticated_user(
    token: str,
    config: Config,
    user_repository: UserRepository,
    organization_user_repository: OrganizationUserRepository,
    organization_id: uuid.UUID | None = None,
    organization_roles: AbstractSet[OrganizationRole] | None = None,
    verified_required: bool = False,
    api_key_service: ApiKeyService | None = None,
    connected_app_service: ConnectedAppTokenService | None = None,
) -> CurrentUserContext:
    api_key = None
    connected_app = None
    if token.startswith(API_KEY_PREFIX):
        if api_key_service is None:
            raise CredentialsException()
        user, api_key = api_key_service.authenticate(token)
        credential_class = CredentialClass.API_KEY
    elif token.startswith(ACCESS_TOKEN_PREFIX):
        if connected_app_service is None or organization_id is None:
            raise CredentialsException()
        user, connected_app = connected_app_service.authenticate(token, organization_id)
        credential_class = CredentialClass.CONNECTED_APP
    else:
        try:
            payload = jwt.decode(token, config.secret_signing_key, algorithms=[JWT_ENCODING_ALGORITHM])
            current_user_id: str | None = payload.get("user_id")
            token_type: str | None = payload.get("token_type")
            credential_class = CredentialClass(payload.get("credential_class"))
            if (
                current_user_id is None
                or token_type != "access"
                or credential_class in {CredentialClass.API_KEY, CredentialClass.CONNECTED_APP}
            ):
                raise CredentialsException()
            user = user_repository.get(uuid.UUID(current_user_id))
            if user is None or (payload.get("stamp") and payload["stamp"] != user.security_stamp):
                raise CredentialsException()
        except InvalidTokenError, ValueError:
            raise CredentialsException()

    if verified_required and user.email_verified_at is None:
        raise EmailNotVerifiedException()

    user_organizations = organization_user_repository.get_by_user_id(user.id)
    user_organization_map = {user_org.organization_id: user_org for user_org in user_organizations}
    organization_ids = list(user_organization_map.keys())
    user_organization = None

    if organization_id:
        user_organization = user_organization_map.get(organization_id, None)
        if not user_organization:
            raise ForbiddenException(detail="You do not have access to this organization")

    if organization_roles and (not user_organization or user_organization.role not in organization_roles):
        raise ForbiddenException(
            detail=f"User {user.id} does not have the required roles: {[role.value for role in organization_roles]}"
        )

    return CurrentUserContext(
        user=user,
        credential_class=credential_class,
        api_key_id=api_key.id if api_key else None,
        connected_app_id=connected_app.id if connected_app else None,
        access_mode=api_key.access_mode if api_key else connected_app.access_mode if connected_app else None,
        organization_ids=organization_ids,
        user_organization_map=user_organization_map,
        current_user_organization=user_organization,
    )


def has_write_access(context: CurrentUserContext) -> bool:
    return context.access_mode != ApiKeyAccessMode.READ_ONLY


def require_write_access(context: CurrentUserContext) -> None:
    if not has_write_access(context):
        if context.connected_app_id is not None:
            raise ForbiddenException(detail="This app was connected with read-only access")
        raise ForbiddenException(detail="This API key is read-only")


def get_current_user(
    organization_roles: AbstractSet[OrganizationRole] | None = None,
    check_platform_admin: bool = False,
    verified_required: bool = False,
    require_organization: bool = True,
) -> Callable[..., CurrentUserContext]:
    @inject
    def wrapper(
        request: Request,
        token: Annotated[str, Depends(oauth2_scheme)],
        user_repository: UserRepository = Injected(UserRepository),
        organization_user_repository: OrganizationUserRepository = Injected(OrganizationUserRepository),
        config: Config = Injected(Config),
        api_key_service: ApiKeyService = Injected(ApiKeyService),
    ) -> CurrentUserContext:
        # Some endpoints (e.g. /auth/me) only need the authenticated user and must work
        # before an org is chosen. The user's full membership map is still populated
        # for the caller.
        organization_id = get_organization_id(request) if require_organization else None
        context = get_authenticated_user(
            token=token,
            config=config,
            user_repository=user_repository,
            organization_user_repository=organization_user_repository,
            organization_id=organization_id,
            organization_roles=organization_roles,
            verified_required=verified_required,
            api_key_service=api_key_service,
        )
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            require_write_access(context)
        if check_platform_admin and not context.user.is_platform_admin:
            raise ForbiddenException(detail=f"User {context.user.id} is not a platform administrator")
        return context

    return wrapper


def require_platform_admin(
    verified_required: bool = False,
) -> Callable[..., CurrentUserContext]:
    @inject
    def wrapper(
        request: Request,
        token: Annotated[str, Depends(oauth2_scheme)],
        user_repository: UserRepository = Injected(UserRepository),
        organization_user_repository: OrganizationUserRepository = Injected(OrganizationUserRepository),
        platform_admin_service: PlatformAdminService = Injected(PlatformAdminService),
        config: Config = Injected(Config),
        api_key_service: ApiKeyService = Injected(ApiKeyService),
    ) -> CurrentUserContext:
        context = get_authenticated_user(
            token=token,
            config=config,
            user_repository=user_repository,
            organization_user_repository=organization_user_repository,
            organization_id=None,
            verified_required=verified_required,
            api_key_service=api_key_service,
        )
        if context.credential_class not in {CredentialClass.USER_SESSION, CredentialClass.API_KEY}:
            raise ForbiddenException(detail="Platform authority requires a user credential")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            require_write_access(context)
        platform_admin_service.require_platform_admin(context.user)
        return context

    return wrapper


def require_platform_viewer() -> Callable[..., CurrentUserContext]:
    """Read access to the Platform Usage page, for a Platform Viewer or Administrator.

    Viewers only read: a route guarded by this must be a GET, and anything else is
    refused here even for a Platform Administrator, so a write can never be put behind
    the viewer's guard by mistake. See
    docs/adr/2026-12-26-platform-viewers-read-usage-without-administering.md.
    """

    @inject
    def wrapper(
        request: Request,
        token: Annotated[str, Depends(oauth2_scheme)],
        user_repository: UserRepository = Injected(UserRepository),
        organization_user_repository: OrganizationUserRepository = Injected(OrganizationUserRepository),
        platform_admin_service: PlatformAdminService = Injected(PlatformAdminService),
        config: Config = Injected(Config),
        api_key_service: ApiKeyService = Injected(ApiKeyService),
    ) -> CurrentUserContext:
        context = get_authenticated_user(
            token=token,
            config=config,
            user_repository=user_repository,
            organization_user_repository=organization_user_repository,
            organization_id=None,
            verified_required=False,
            api_key_service=api_key_service,
        )
        if context.credential_class not in {CredentialClass.USER_SESSION, CredentialClass.API_KEY}:
            raise ForbiddenException(detail="Platform authority requires a user credential")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            raise ForbiddenException(detail="Platform Viewer access is read-only.")
        if not platform_admin_service.is_platform_viewer(context.user):
            raise ForbiddenException(detail="This page requires platform viewer access.")
        return context

    return wrapper
