from collections.abc import Awaitable, Callable
from enum import StrEnum

from byok_database import MembershipRole
from fastapi import HTTPException, Response

from byok_control_api.gateway_service import GatewayService
from byok_control_api.identity import Session
from byok_control_api.tenancy import Permission, Tenant, TenantService


class GatewayAction(StrEnum):
    READ = "read"
    CREATE = "create"
    UPDATE = "update"
    ARCHIVE = "archive"


GATEWAY_PERMISSIONS = {
    MembershipRole.VIEWER: frozenset({GatewayAction.READ}),
    MembershipRole.ADMIN: frozenset(
        {GatewayAction.READ, GatewayAction.CREATE, GatewayAction.UPDATE}
    ),
    MembershipRole.OWNER: frozenset(GatewayAction),
}


def gateway_access(action: GatewayAction) -> Callable[..., Awaitable[GatewayService]]:
    async def dependency(tenant: Tenant, session: Session, response: Response) -> GatewayService:
        response.headers["Cache-Control"] = "no-store"
        current = tenant
        if action != GatewayAction.READ:
            # Match membership updates' lock order: organization first, then gateway.
            # Role revocation and gateway mutations cannot race past this authorization.
            current = await TenantService(session, tenant).authorize(Permission.READ)
        if action not in GATEWAY_PERMISSIONS[current.role]:
            raise HTTPException(status_code=403, detail="Insufficient gateway permissions")
        return GatewayService(session, organization_id=current.organization_id)

    return dependency
