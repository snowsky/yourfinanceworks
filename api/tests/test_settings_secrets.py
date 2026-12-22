"""Payment keys and user credentials never leave the server."""

from core.models.models import MasterUser
from core.routers.super_admin.users import _public_fields
from core.utils.secret_settings import MASK, mask_setting_value, merge_secret_fields

STORED = {"provider": "stripe", "stripe": {"publishableKey": "pk", "secretKey": "s1", "webhookSecret": "w1"}}


def test_stripe_secrets_are_masked_without_touching_the_original():
    masked = mask_setting_value("payment_settings", STORED)
    assert masked["stripe"] == {"publishableKey": "pk", "secretKey": MASK, "webhookSecret": MASK}
    assert STORED["stripe"]["secretKey"] == "s1"


def test_saving_the_mask_keeps_the_stored_key_and_a_new_value_replaces_it():
    sent = {"provider": "stripe", "stripe": {"publishableKey": "pk2", "secretKey": MASK, "webhookSecret": "w2"}}
    merged = merge_secret_fields("payment_settings", sent, STORED)
    assert merged["stripe"] == {"publishableKey": "pk2", "secretKey": "s1", "webhookSecret": "w2"}
    assert sent["stripe"]["secretKey"] == MASK


def test_the_mask_is_never_stored_when_there_is_no_key():
    sent = {"stripe": {"secretKey": MASK}}
    assert merge_secret_fields("payment_settings", sent, None) == {"stripe": {}}


def test_user_responses_carry_no_credentials():
    user = MasterUser(id=1, email="a@example.com", hashed_password="x", mfa_factor_secrets={"totp": "y"})
    fields = _public_fields(user)
    assert "hashed_password" not in fields and "mfa_factor_secrets" not in fields
    assert fields["email"] == "a@example.com"
