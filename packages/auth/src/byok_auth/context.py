from pydantic import BaseModel, ConfigDict


class AuthContext(BaseModel):
    """Identity passed to application services after authentication.

    F01 defines the boundary only. Key generation and validation belong to F04.
    """

    model_config = ConfigDict(frozen=True)

    organization_id: str
    subject_id: str
    scopes: frozenset[str] = frozenset()
