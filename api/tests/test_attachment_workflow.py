"""Uploading, finding and describing an inventory item's files."""
from __future__ import annotations

import io

import pytest
from PIL import Image

from config import config
from core.services import file_storage_service as storage_module
from core.services.attachment_service import AttachmentService


@pytest.fixture
def service(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_PATH", str(tmp_path))
    monkeypatch.setattr(storage_module.file_storage_service, "base_path", tmp_path)
    service = AttachmentService(db_session)
    service.cloud_storage_service = None  # local storage only
    monkeypatch.setattr(service, "_get_tenant_context", lambda: "1")
    return service


@pytest.fixture
def photo():
    data = io.BytesIO()
    Image.new("RGB", (800, 600), color="red").save(data, format="JPEG")
    return data.getvalue()


@pytest.mark.asyncio
async def test_an_uploaded_photo_can_be_found_and_made_primary(
        service, photo, sample_inventory_item, sample_user):
    item_id = sample_inventory_item.id
    uploaded = await service.upload_attachment(
        item_id=item_id, file_content=photo, original_filename="product.jpg",
        attachment_type="image", user_id=sample_user.id, description="Front")
    assert uploaded is not None
    assert (uploaded.filename, uploaded.file_size, uploaded.image_width) == ("product.jpg", len(photo), 800)

    assert await service.retrieve_file_content(uploaded.id, sample_user.id) is not None
    assert (await service.duplicate_check(uploaded.file_hash, item_id)).id == uploaded.id

    assert service.get_primary_image(item_id) is None
    await service.set_primary_image(item_id, uploaded.id)
    assert service.get_primary_image(item_id).id == uploaded.id

    changed = await service.update_attachment_metadata(
        attachment_id=uploaded.id, metadata={"description": "Back"}, user_id=sample_user.id)
    assert changed.description == "Back"


@pytest.mark.asyncio
async def test_a_file_that_is_not_what_it_claims_is_refused(service, sample_inventory_item, sample_user):
    refused = await service.upload_attachment(
        item_id=sample_inventory_item.id, file_content=b"#!/bin/sh\necho hello\n",
        original_filename="product.jpg", attachment_type="image", user_id=sample_user.id)
    assert refused is None
    assert service.get_item_attachments(sample_inventory_item.id) == []
