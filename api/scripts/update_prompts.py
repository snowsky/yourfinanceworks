"""Sync shipped default prompts into every tenant database.

Same rules as the API's startup sync (PromptService.sync_default_prompts):
system-managed prompts are refreshed; prompts a tenant customised are never
overwritten, only reported. Run after changing core/constants/default_prompts.py
if you don't want to wait for an API restart.
"""
import logging
import os
import sys

# Add api directory to path for imports
sys.path.append(os.path.abspath(os.path.dirname(__file__) + "/.."))

from core.models.database import get_master_db, set_tenant_context
from core.models.models import Tenant
from core.services.tenant_database_manager import tenant_db_manager
from commercial.prompt_management.services.prompt_service import PromptService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def sync_tenant(tenant: Tenant) -> dict:
    set_tenant_context(tenant.id)
    db = tenant_db_manager.get_tenant_session(tenant.id)()
    try:
        return PromptService(db).sync_default_prompts()
    finally:
        db.close()


def main() -> None:
    master_db = next(get_master_db())
    tenants = master_db.query(Tenant).all()
    logger.info(f"Syncing default prompts for {len(tenants)} tenants...")

    for tenant in tenants:
        try:
            counts = sync_tenant(tenant)
            logger.info(f"Tenant {tenant.name} (ID: {tenant.id}): {counts}")
        except Exception as e:
            logger.error(f"❌ Error processing tenant {tenant.name} (ID: {tenant.id}): {e}")

    logger.info("✅ Prompt sync completed")


if __name__ == "__main__":
    main()
