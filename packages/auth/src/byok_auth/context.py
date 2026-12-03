from pydantic import BaseModel, ConfigDict


class AuthContext(BaseModel):
    """Identity passed to application services after authentication.

    Sessions and gateway API keys resolve to an identity before application operations.
    """

    model_config = ConfigDict(frozen=True)

    organization_id: str
    subject_id: str
    scopes: frozenset[str] = frozenset()
