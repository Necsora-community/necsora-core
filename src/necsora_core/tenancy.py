"""Multi-tenancy: the application tenant in the path, the customer tenant in the token.

A multi-tenant component keeps its data per application tenant and puts every operation under
``/v1/tenants/{tenantId}/...``. Two identifiers are involved (see the Necsora conventions):

* the **customer tenant** is the ``tid`` claim of the token, so a caller cannot choose it;
* the **application tenant** is ``{tenantId}``, an opaque identifier the application chooses
  for its own customers. It is not a credential: it only says where inside the customer's
  data the call works.

Always key data by both::

    router = APIRouter(prefix="/tenants/{tenantId}")      # included with prefix="/v1"
    CanRead = Annotated[Principal, Depends(require_scopes("notes:read", customer=True))]

    @router.get("/notes")
    def list_notes(principal: CanRead, tenant: TenantDep, session: SessionDep):
        query = select(Note).where(Note.customer_id == tenant.customer_id,
                                   Note.tenant_id == tenant.id)
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Path, Request

from necsora_core import context
from necsora_core.auth import Principal, get_principal
from necsora_core.errors import Forbidden

TENANT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"


@dataclass(frozen=True)
class Tenant:
    """Where a call works: the customer (from the token) and its application tenant (path)."""

    customer_id: str
    id: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.customer_id, self.id)


async def current_tenant(
    request: Request,
    tenant_id: Annotated[
        str,
        Path(
            alias="tenantId",
            pattern=TENANT_ID_PATTERN,
            description="Application tenant, chosen by the calling application",
        ),
    ],
    principal: Annotated[Principal, Depends(get_principal)],
) -> Tenant:
    """FastAPI dependency for routes under ``/tenants/{tenantId}``: checks the token carries a
    customer tenant and returns the (customer, application tenant) pair."""
    if not principal.customer_id:
        raise Forbidden("The token does not carry a customer tenant (tid claim)")
    context.tenant_id.set(tenant_id)
    request.state.tenant_id = tenant_id
    return Tenant(customer_id=principal.customer_id, id=tenant_id)


TenantDep = Annotated[Tenant, Depends(current_tenant)]
