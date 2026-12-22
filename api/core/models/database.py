from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base
from sqlalchemy.orm import sessionmaker
from contextvars import ContextVar
import os
import logging
from fastapi import HTTPException
from core.constants.error_codes import TENANT_CONTEXT_REQUIRED
from core.utils.db_pool_config import pool_engine_kwargs

logger = logging.getLogger(__name__)

# Get database URL from environment
DATABASE_URL = os.getenv("DATABASE_URL")

SQLALCHEMY_DATABASE_URL = DATABASE_URL

# Context variable to store current tenant ID
current_tenant_id: ContextVar[int] = ContextVar('current_tenant_id', default=None)
# Email of the signed-in user making this request, for audit trails
current_actor_email: ContextVar[str] = ContextVar('current_actor_email', default=None)

# Configure engine based on database type
if DATABASE_URL and DATABASE_URL.startswith("postgresql"):
    # PostgreSQL configuration - This is the master database
    engine = create_engine(
        DATABASE_URL,
        # Primary master engine: a single shared pool with a larger baseline than the
        # per-tenant pools. Env-tunable via DB_MASTER_POOL_* (defaults below preserve
        # the prior hardcoded 10/20, pool_timeout=10, pool_recycle=300, pre_ping=True).
        **pool_engine_kwargs("DB_MASTER_POOL", pool_size=10, max_overflow=20),
    )
else:
    # SQLite configuration - This is the master database
    # Use a default SQLite URL if DATABASE_URL is None
    sqlite_url = DATABASE_URL or "sqlite:///./test.db"
    engine = create_engine(
        sqlite_url, 
        connect_args={"check_same_thread": False}
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# Master database dependency (for tenant management)
def get_master_db():
    """Get database session for master database (tenant management)"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Default database dependency - routes to tenant database if context exists
def get_db():
    """
    Get database session - routes to tenant database if context exists,
    otherwise raises an error for tenant-specific endpoints
    """
    tenant_id = current_tenant_id.get()
    
    if tenant_id is None:
        # Instead of falling back, raise an error
        logger.error("No tenant context found, refusing to use master database for tenant-specific endpoint")
        logger.error("This usually indicates a session expiry or missing authentication token")
        raise HTTPException(
            status_code=401,
            detail=TENANT_CONTEXT_REQUIRED
        )
    
    # Import here to avoid circular imports
    from core.services.tenant_database_manager import tenant_db_manager
    
    db = None
    try:
        # Try to get tenant session
        SessionLocal_tenant = tenant_db_manager.get_tenant_session(tenant_id)
        db = SessionLocal_tenant()
        yield db
        
    except Exception as e:
        # Errors raised by the endpoint arrive here too (FastAPI throws them
        # into this generator at the yield). Roll back and re-raise; never
        # try to create or rebuild the tenant database from a request.
        if db is not None:
            try:
                db.rollback()
                db.close()
            except Exception:
                pass
            db = None
        if not isinstance(e, HTTPException):
            logger.error(f"Tenant database error for tenant {tenant_id}: {type(e).__name__}: {e}")
        raise
    finally:
        # Ensure database session is always closed
        if db is not None:
            try:
                db.rollback()
                db.close()
            except Exception:
                pass

def set_tenant_context(tenant_id: int):
    """Set the current tenant context"""
    current_tenant_id.set(tenant_id)

def clear_tenant_context():
    """Clear the current tenant context"""
    current_tenant_id.set(None)
    current_actor_email.set(None)

def get_tenant_context() -> int:
    """Get the current tenant context"""
    return current_tenant_id.get() 