from datetime import UTC, datetime, timedelta

import pytest
from byok_contracts.api_keys import KeyCreate, KeyRotate
from pydantic import ValidationError


@pytest.mark.parametrize("scopes", [[], ["admin"], ["models:read", "models:read"]])
def test_invalid_key_scopes(scopes: list[str]) -> None:
    with pytest.raises(ValidationError):
        KeyCreate(name="Service", scopes=scopes)


@pytest.mark.parametrize("expiry", [datetime(2030, 1, 1), datetime.now(UTC) - timedelta(days=1)])
def test_invalid_key_expiry(expiry: datetime) -> None:
    with pytest.raises(ValidationError):
        KeyCreate(name="Service", expires_at=expiry)


@pytest.mark.parametrize("overlap", [-1, 3601, True, "60"])
def test_invalid_rotation_overlap(overlap: object) -> None:
    with pytest.raises(ValidationError):
        KeyRotate.model_validate({"overlap_seconds": overlap})
