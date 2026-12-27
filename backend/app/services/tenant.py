from typing import Any
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import NotFoundError


def organization_scope(model: Any, organization_id: UUID) -> Any:
    """Return a WHERE clause that limits a tenant model to one organization."""
    return model.organization_id == organization_id


def scoped_select(model: Any, organization_id: UUID) -> Select[Any]:
    """Build a SELECT that only reads rows owned by the given organization."""
    return select(model).where(organization_scope(model, organization_id))


async def get_organization_resource[TenantModel](
    session: AsyncSession,
    model: type[TenantModel],
    resource_id: UUID,
    organization_id: UUID,
) -> TenantModel:
    """Fetch one tenant resource or raise 404, without revealing other tenants' rows."""
    result = await session.execute(
        scoped_select(model, organization_id).where(model.id == resource_id)  # type: ignore[attr-defined]
    )
    resource = result.scalar_one_or_none()
    if resource is None:
        raise NotFoundError("Resource not found.", code="resource_not_found")
    return resource
