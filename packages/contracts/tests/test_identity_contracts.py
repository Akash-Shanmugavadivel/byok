import pytest
from byok_contracts.identity import RegisterRequest, SignInRequest
from pydantic import ValidationError


def test_registration_normalizes_email_and_masks_password() -> None:
    payload = RegisterRequest(
        email=" Learner@Example.com ", password="long-secret-password", display_name=" Learner "
    )
    assert str(payload.email) == "learner@example.com"
    assert payload.display_name == "Learner"
    assert "long-secret-password" not in payload.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [{"email": "invalid"}, {"password": "short"}, {"display_name": "  "}, {"role": "owner"}],
)
def test_registration_rejects_invalid_input(change: dict[str, str]) -> None:
    fields = dict(
        email="learner@example.com", password="long-secret-password", display_name="Learner"
    )
    fields.update(change)
    with pytest.raises(ValidationError):
        RegisterRequest(**fields)


def test_sign_in_accepts_existing_short_password_for_verification() -> None:
    assert (
        SignInRequest(email="learner@example.com", password="old").password.get_secret_value()
        == "old"
    )
