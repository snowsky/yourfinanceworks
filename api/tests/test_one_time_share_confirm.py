"""One-time public share links are used up by the recipient's confirmation, not by a prefetch."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.routers import share_tokens as st
from core.schemas.share_token import ShareTokenAccessRequest


def _share(access_type="public", max_access_count=1, access_count=0):
    return SimpleNamespace(
        access_type=access_type, max_access_count=max_access_count, access_count=access_count,
        password_hash=None, security_answer_hash=None, security_question=None,
    )


def test_a_get_does_not_open_a_one_time_public_link():
    with pytest.raises(HTTPException) as exc:
        st._validate_share_access(_share(), None)
    assert exc.value.status_code == 401
    assert exc.value.detail["code"] == "share_confirm_required"


def test_the_recipients_confirmation_opens_it():
    st._validate_share_access(_share(), ShareTokenAccessRequest())  # no exception


def test_a_used_link_is_gone_whichever_way_it_is_opened():
    for payload in (None, ShareTokenAccessRequest()):
        with pytest.raises(HTTPException) as exc:
            st._validate_share_access(_share(access_count=1), payload)
        assert exc.value.status_code == 410


def test_an_unlimited_public_link_still_opens_on_a_plain_get():
    st._validate_share_access(_share(max_access_count=None), None)


def test_protected_links_still_ask_for_their_password_first():
    with pytest.raises(HTTPException) as exc:
        st._validate_share_access(_share(access_type="password"), None)
    assert exc.value.detail["code"] == "share_access_required"
