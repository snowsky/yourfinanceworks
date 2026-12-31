# Copyright (c) 2026 YourFinanceWORKS
# This file is part of YourFinanceWORKS, which uses a split-licensing model.
# Core components are licensed under GNU AGPLv3.
# Commercial components are licensed under the YourFinanceWORKS Commercial License.
# See LICENSE-AGPLv3.txt and LICENSE-COMMERCIAL.txt for details.

from sqlalchemy import create_engine, event, text, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.engine import Engine
from datetime import datetime, timezone
import logging
from sqlalchemy.engine.url import make_url
import os
import time

from core.models.models import Base
from core.models.models_per_tenant import Base as TenantBase, User as TenantUser
from core.models.database import (
    SQLALCHEMY_DATABASE_URL,
    get_master_db,
    set_tenant_context,
)
from scripts.reset_users_id_sequences import reset_all_users_id_sequences
from core.services.tenant_database_manager import tenant_db_manager

def _if_not_exists(conn) -> str:
    """``IF NOT EXISTS `` on PostgreSQL. Every API replica runs db_init at
    startup, so two of them can add the same column at once; without this the
    loser fails with DuplicateColumn and skips the rest of its checks."""
    return "IF NOT EXISTS " if conn.dialect.name == "postgresql" else ""


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Enable foreign key support for SQLite (kept minimal)
if make_url(SQLALCHEMY_DATABASE_URL).get_backend_name() == "sqlite":

    @event.listens_for(Engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def wait_for_database(database_url, max_retries=30, retry_delay=2):
    """Wait for database to be available."""
    logger.info("Waiting for database to be available...")

    for attempt in range(max_retries):
        try:
            engine = create_engine(database_url)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("Database is available")
            return True
        except Exception as e:
            logger.info(
                f"Database not ready (attempt {attempt + 1}/{max_retries}): {e}"
            )
            if attempt < max_retries - 1:
                time.sleep(retry_delay)

    logger.error("Database did not become available within the timeout period")
    return False


def ensure_required_columns(database_url):
    """Ensure all required columns exist in tables."""
    try:
        engine = create_engine(database_url)

        with engine.connect() as conn:
            inspector = inspect(conn)

            # Check and add missing columns to master_users table
            if "master_users" in inspector.get_table_names():
                columns = inspector.get_columns("master_users")
                existing_columns = {col["name"] for col in columns}

                required_columns = {
                    "must_reset_password": "BOOLEAN NOT NULL DEFAULT FALSE",
                    "password_changed_at": "TIMESTAMP WITH TIME ZONE",
                    "show_analytics": "BOOLEAN NOT NULL DEFAULT FALSE",
                    "theme": "VARCHAR DEFAULT 'system'",
                    "count_against_license": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "azure_ad_id": "VARCHAR(255)",
                    "azure_tenant_id": "VARCHAR(255)",
                    # MFA chain columns (mirrors alembic 018_add_mfa_chain_columns).
                    # Listed here because db_init runs on every startup while
                    # alembic does not, so pre-existing DBs created before
                    # migration 018 land in a broken state otherwise.
                    "mfa_chain_enabled": "BOOLEAN NOT NULL DEFAULT FALSE",
                    "mfa_chain_mode": "VARCHAR NOT NULL DEFAULT 'fixed'",
                    "mfa_chain_factors": "JSON",
                    "mfa_factor_secrets": "JSON",
                }

                for col_name, col_definition in required_columns.items():
                    if col_name not in existing_columns:
                        logger.info(
                            f"Adding missing column to master_users: {col_name}"
                        )
                        conn.execute(
                            text(
                                f"ALTER TABLE master_users ADD COLUMN {_if_not_exists(conn)}{col_name} {col_definition}"
                            )
                        )
                        conn.commit()
                        logger.info(
                            f"Successfully added column to master_users: {col_name}"
                        )

            # Check and add missing columns to tenants table
            if "tenants" in inspector.get_table_names():
                columns = inspector.get_columns("tenants")
                existing_columns = {col["name"] for col in columns}

                required_columns_tenants = {
                    "is_enabled": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "allow_join_lookup": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "join_lookup_exact_match": "BOOLEAN NOT NULL DEFAULT FALSE",
                    "count_against_license": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "archived_at": "TIMESTAMP",
                    "archived_by_id": "INTEGER",
                    "archive_reason": "TEXT",
                    "portal_public_id": "VARCHAR",
                }

                for col_name, col_definition in required_columns_tenants.items():
                    if col_name not in existing_columns:
                        logger.info(f"Adding missing column to tenants: {col_name}")
                        conn.execute(
                            text(
                                f"ALTER TABLE tenants ADD COLUMN {_if_not_exists(conn)}{col_name} {col_definition}"
                            )
                        )
                        conn.commit()
                        logger.info(f"Successfully added column to tenants: {col_name}")

            # Check and add missing columns to global_installation_info table
            if "global_installation_info" in inspector.get_table_names():
                columns = inspector.get_columns("global_installation_info")
                existing_columns = {col["name"] for col in columns}

                required_columns_global = {
                    "allow_password_signup": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "allow_sso_signup": "BOOLEAN NOT NULL DEFAULT TRUE",
                    "license_scope": "VARCHAR(20)",
                    "max_tenants": "INTEGER",
                    "max_users": "INTEGER",
                }

                for col_name, col_definition in required_columns_global.items():
                    if col_name not in existing_columns:
                        logger.info(f"Adding missing column to global_installation_info: {col_name}")
                        conn.execute(
                            text(
                                f"ALTER TABLE global_installation_info ADD COLUMN {_if_not_exists(conn)}{col_name} {col_definition}"
                            )
                        )
                        conn.commit()
                        logger.info(f"Successfully added column to global_installation_info: {col_name}")

            # API key expiry (enforced at authentication time)
            if "api_clients" in inspector.get_table_names():
                existing_columns = {col["name"] for col in inspector.get_columns("api_clients")}
                if "expires_at" not in existing_columns:
                    logger.info("Adding missing column to api_clients: expires_at")
                    conn.execute(text(f"ALTER TABLE api_clients ADD COLUMN {_if_not_exists(conn)}expires_at TIMESTAMP WITH TIME ZONE"))
                    conn.commit()

            # Check and add missing columns to installation_info table (per-tenant)
            if "installation_info" in inspector.get_table_names():
                columns = inspector.get_columns("installation_info")
                existing_columns = {col["name"] for col in columns}

                required_columns_install = {
                    "license_scope": "VARCHAR(20)",
                }

                for col_name, col_definition in required_columns_install.items():
                    if col_name not in existing_columns:
                        logger.info(f"Adding missing column to installation_info: {col_name}")
                        conn.execute(
                            text(
                                f"ALTER TABLE installation_info ADD COLUMN {_if_not_exists(conn)}{col_name} {col_definition}"
                            )
                        )
                        conn.commit()
                        logger.info(f"Successfully added column to installation_info: {col_name}")

        return True

    except Exception as e:
        logger.error(f"Error ensuring required columns: {e}")
        return False


def ensure_tenant_required_columns(tenant_db_url: str, tenant_id: int) -> bool:
    """Ensure required columns exist on per-tenant tables.

    db_init runs on every startup while alembic does not, so pre-existing
    tenant DBs created before a column-adding migration must be patched here
    or they will diverge from the SQLAlchemy model and break queries.
    """
    try:
        engine = create_engine(tenant_db_url)
        with engine.connect() as conn:
            inspector = inspect(conn)

            # Existing tenants use create_all at startup, which cannot add
            # columns to an existing expenses table (mirrors 007/028).
            if "expenses" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("expenses")}
                for column, definition in {"project_id": "INTEGER", "invoiced": "BOOLEAN DEFAULT FALSE"}.items():
                    if column not in existing:
                        logger.info(f"[tenant {tenant_id}] Adding expenses.{column}")
                        clause = "IF NOT EXISTS " if conn.dialect.name == "postgresql" else ""
                        conn.execute(text(f"ALTER TABLE expenses ADD COLUMN {clause}{column} {definition}"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_expenses_project_id ON expenses (project_id)"))
                conn.commit()

            # bank_statements: rollup_expense_id (mirrors alembic 025).
            if "bank_statements" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("bank_statements")}
                if "rollup_expense_id" not in existing:
                    logger.info(
                        f"[tenant {tenant_id}] Adding bank_statements.rollup_expense_id"
                    )
                    conn.execute(
                        text(
                            "ALTER TABLE bank_statements "
                            f"ADD COLUMN {_if_not_exists(conn)}rollup_expense_id INTEGER "
                            "REFERENCES expenses(id) ON DELETE SET NULL"
                        )
                    )
                    conn.commit()

            # users: theme preference (mirrors models_per_tenant default).
            # The /auth/me update path writes the tenant user's theme, so
            # pre-existing tenant DBs need this column or the write will fail.
            if "users" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("users")}
                if "theme" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding users.theme")
                    conn.execute(
                        text(f"ALTER TABLE users ADD COLUMN {_if_not_exists(conn)}theme VARCHAR DEFAULT 'system'")
                    )
                    conn.commit()
                if "own_expenses_only" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding users.own_expenses_only")
                    conn.execute(
                        text(
                            f"ALTER TABLE users ADD COLUMN {_if_not_exists(conn)}"
                            "own_expenses_only BOOLEAN NOT NULL DEFAULT FALSE"
                        )
                    )
                    conn.commit()

            # prompt_templates: based_on_default_sha (mirrors alembic 032).
            if "prompt_templates" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("prompt_templates")}
                if "based_on_default_sha" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding prompt_templates.based_on_default_sha")
                    conn.execute(
                        text(f"ALTER TABLE prompt_templates ADD COLUMN {_if_not_exists(conn)}based_on_default_sha VARCHAR(64)")
                    )
                    conn.commit()

            # invoices: payment-reminder (dunning) bookkeeping columns.
            if "invoices" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("invoices")}
                invoice_cols = {
                    "reminder_last_offset": "INTEGER",
                    "reminder_last_sent_at": "TIMESTAMP",
                }
                for col_name, col_def in invoice_cols.items():
                    if col_name not in existing:
                        logger.info(f"[tenant {tenant_id}] Adding invoices.{col_name}")
                        conn.execute(
                            text(f"ALTER TABLE invoices ADD COLUMN {_if_not_exists(conn)}{col_name} {col_def}")
                        )
                        conn.commit()

            # anomalies: resolution-workflow columns (Slice 1). status is the
            # source of truth; backfill pre-existing rows from is_dismissed so
            # the NOT NULL default is correct for historical data.
            if "anomalies" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("anomalies")}
                if "status" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding anomalies.status")
                    conn.execute(
                        text(
                            "ALTER TABLE anomalies "
                            f"ADD COLUMN {_if_not_exists(conn)}status VARCHAR(20) NOT NULL DEFAULT 'open'"
                        )
                    )
                    conn.execute(
                        text(
                            "UPDATE anomalies SET status = 'dismissed' "
                            "WHERE is_dismissed = true"
                        )
                    )
                    conn.commit()
                if "resolution_note" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding anomalies.resolution_note")
                    conn.execute(
                        text(f"ALTER TABLE anomalies ADD COLUMN {_if_not_exists(conn)}resolution_note TEXT")
                    )
                    conn.commit()
                if "alerted_at" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding anomalies.alerted_at")
                    conn.execute(
                        text(f"ALTER TABLE anomalies ADD COLUMN {_if_not_exists(conn)}alerted_at TIMESTAMP WITH TIME ZONE")
                    )
                    conn.commit()

            # Sample-data flag for onboarding (mirrors models_per_tenant).
            for table in ("clients", "invoices", "expenses"):
                if table in inspector.get_table_names():
                    cols = {c["name"] for c in inspector.get_columns(table)}
                    if "is_sample" not in cols:
                        logger.info(f"[tenant {tenant_id}] Adding {table}.is_sample")
                        conn.execute(
                            text(f"ALTER TABLE {table} ADD COLUMN {_if_not_exists(conn)}is_sample BOOLEAN NOT NULL DEFAULT FALSE")
                        )
                        conn.commit()

            # email_notification_settings: anomaly alert preference (Slice 2).
            # Pre-existing tenant DBs predate this column, which breaks every
            # notification send (UndefinedColumn) and poisons the caller's
            # transaction for the rest of the request.
            if "email_notification_settings" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("email_notification_settings")}
                if "anomaly_alert" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding email_notification_settings.anomaly_alert")
                    conn.execute(
                        text(f"ALTER TABLE email_notification_settings ADD COLUMN {_if_not_exists(conn)}anomaly_alert BOOLEAN DEFAULT TRUE")
                    )
                    conn.commit()

            # clients: searchable email_hash for client-portal login lookup.
            # Existing rows are backfilled separately (needs tenant context to
            # decrypt the email); the column is added here so writes don't fail.
            if "clients" in inspector.get_table_names():
                existing = {c["name"] for c in inspector.get_columns("clients")}
                if "email_hash" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding clients.email_hash")
                    conn.execute(text(f"ALTER TABLE clients ADD COLUMN {_if_not_exists(conn)}email_hash VARCHAR(64)"))
                    conn.execute(
                        text("CREATE INDEX IF NOT EXISTS ix_clients_email_hash ON clients (email_hash)")
                    )
                    conn.commit()
                # owner_user_id: some older tenant DBs predate this column, which
                # breaks every full-entity Client query (UndefinedColumn).
                if "owner_user_id" not in existing:
                    logger.info(f"[tenant {tenant_id}] Adding clients.owner_user_id")
                    conn.execute(
                        text(f"ALTER TABLE clients ADD COLUMN {_if_not_exists(conn)}owner_user_id INTEGER REFERENCES users(id)")
                    )
                    conn.execute(
                        text("CREATE INDEX IF NOT EXISTS ix_clients_owner_user_id ON clients (owner_user_id)")
                    )
                    conn.commit()

            # investment_holdings: prices need more than two decimals (mirrors alembic 033).
            if conn.dialect.name == "postgresql" and "investment_holdings" in inspector.get_table_names():
                for column in inspector.get_columns("investment_holdings"):
                    if column["name"] in ("current_price", "imported_price") and column["type"].scale == 2:
                        logger.info(f"[tenant {tenant_id}] Widening investment_holdings.{column['name']}")
                        # Rewrites the table: rather retry at the next start than wait for a busy worker
                        conn.execute(text("SET LOCAL lock_timeout = '10s'"))
                        conn.execute(
                            text(f"ALTER TABLE investment_holdings ALTER COLUMN {column['name']} TYPE NUMERIC(22, 6)")
                        )
                        conn.commit()
        return True
    except Exception as e:
        logger.error(f"[tenant {tenant_id}] Error ensuring tenant columns: {e}")
        return False


def sync_users_to_tenant_db(tenant_id: int):
    """Sync only admin users from master database to tenant database"""
    try:
        logger.info(f"Syncing admin users to tenant database {tenant_id}")

        # Get master database session
        master_db = next(get_master_db())

        try:
            # Get only admin users for this tenant from master database
            # Only the first user (tenant admin) should be in both master and tenant databases
            from core.models.models import Tenant, MasterUser

            master_users = (
                master_db.query(MasterUser)
                .filter(MasterUser.tenant_id == tenant_id)
                .order_by(MasterUser.id)
                .all()
            )

            if not master_users:
                logger.info(f"No users found for tenant {tenant_id}")
                return

            # Only sync the first user (tenant admin) - others should only be in tenant DB
            admin_user = master_users[0]  # First user is the tenant admin
            logger.info(
                f"Syncing admin user {admin_user.email} to tenant database {tenant_id}"
            )

            # Set tenant context
            set_tenant_context(tenant_id)

            # Get tenant database session
            tenant_session = tenant_db_manager.get_tenant_session(tenant_id)
            tenant_db = tenant_session()

            try:
                # Check if admin user already exists in tenant database (by email or ID)
                existing_user = (
                    tenant_db.query(TenantUser)
                    .filter(
                        (TenantUser.email == admin_user.email)
                        | (TenantUser.id == admin_user.id)
                    )
                    .first()
                )

                if not existing_user:
                    # Create admin user in tenant database
                    tenant_user = TenantUser(
                        email=admin_user.email,
                        hashed_password=admin_user.hashed_password,
                        first_name=admin_user.first_name,
                        last_name=admin_user.last_name,
                        role=admin_user.role,
                        is_active=admin_user.is_active,
                        is_superuser=admin_user.is_superuser,
                        is_verified=admin_user.is_verified,
                        google_id=admin_user.google_id,
                        created_at=admin_user.created_at,
                        updated_at=admin_user.updated_at,
                    )

                    tenant_db.add(tenant_user)
                    logger.info(
                        f"Created admin user {admin_user.email} in tenant database {tenant_id}"
                    )
                else:
                    # Update existing admin user if needed
                    existing_user.email = admin_user.email
                    existing_user.hashed_password = admin_user.hashed_password
                    existing_user.first_name = admin_user.first_name
                    existing_user.last_name = admin_user.last_name
                    existing_user.role = admin_user.role
                    existing_user.is_active = admin_user.is_active
                    existing_user.is_superuser = admin_user.is_superuser
                    existing_user.is_verified = admin_user.is_verified
                    existing_user.google_id = admin_user.google_id
                    existing_user.updated_at = datetime.now(timezone.utc)
                    logger.info(
                        f"Updated existing admin user {admin_user.email} in tenant database {tenant_id}"
                    )

                tenant_db.commit()
                logger.info(
                    f"Successfully synced admin user to tenant database {tenant_id}"
                )

            finally:
                tenant_db.close()

        finally:
            master_db.close()

    except Exception as e:
        logger.error(
            f"Error syncing admin user to tenant database {tenant_id}: {str(e)}"
        )
        raise e


def create_gamification_tables(database_url):
    """Create gamification tables using SQLAlchemy models."""
    try:
        from core.models.gamification import Base as GamificationBase

        engine = create_engine(database_url)

        # Create all gamification tables from models
        GamificationBase.metadata.create_all(bind=engine)

        logger.info("Gamification tables created successfully using SQLAlchemy models")
        return True

    except Exception as e:
        logger.error(f"Error creating gamification tables: {e}")
        return False


def init_db():
    """Initialize database with essential setup.

    Always clears DB_INIT_PHASE on exit. While that flag is "true",
    EncryptedColumn skips decryption on the main thread and returns raw
    ciphertext, so a failed init (e.g. Postgres still starting) must not leave
    it set for the lifetime of the process (main.py keeps the app running).
    """
    try:
        _run_init_db()
    finally:
        os.environ["DB_INIT_PHASE"] = "false"


def _run_init_db():
    logger.info("Starting database initialization...")

    # Set environment variable to indicate we're in database initialization phase
    os.environ["DB_INIT_PHASE"] = "true"

    # Step 1: Wait for database to be available
    if not wait_for_database(SQLALCHEMY_DATABASE_URL):
        logger.error("Database is not available")
        raise Exception("Database connection failed")

    # Step 2: Ensure all required columns exist (handles schema evolution)
    if not ensure_required_columns(SQLALCHEMY_DATABASE_URL):
        logger.error("Failed to ensure required columns")
        # Continue anyway as this is just a safety check

    # Create database engine
    if make_url(SQLALCHEMY_DATABASE_URL).get_backend_name() == "sqlite":
        engine = create_engine(
            SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
        )
    else:
        engine = create_engine(SQLALCHEMY_DATABASE_URL)

    # Create all tables in the main (master) DB from SQLAlchemy models
    Base.metadata.create_all(bind=engine)

    # Create analytics table in master DB
    from core.models.analytics import Base as AnalyticsBase

    AnalyticsBase.metadata.create_all(bind=engine)

    # Create gamification tables in master DB
    create_gamification_tables(SQLALCHEMY_DATABASE_URL)

    # Create all tables for every tenant
    master_db = next(get_master_db())
    from core.models.models import Tenant

    tenants = master_db.query(Tenant).all()
    for tenant in tenants:
        logger.info(f"Ensuring tables for tenant {tenant.id}...")
        db_url_template = os.environ.get(
            "TENANT_DB_URL_TEMPLATE",
            "postgresql://postgres:password@postgres-master:5432/tenant_{tenant_id}",
        )
        tenant_db_url = db_url_template.format(tenant_id=tenant.id)
        db_name = f"tenant_{tenant.id}"
        # Build admin URL (replace db name with 'postgres')
        admin_db_url = tenant_db_url.rsplit("/", 1)[0] + "/postgres"
        admin_engine = create_engine(admin_db_url, isolation_level="AUTOCOMMIT")
        with admin_engine.connect() as conn:
            result = conn.execute(
                text(f"SELECT 1 FROM pg_database WHERE datname=:db_name"),
                {"db_name": db_name},
            )
            if not result.scalar():
                # Explicitly cast to int to prevent SQL injection.
                # CREATE DATABASE cannot use parameterized queries in PostgreSQL,
                # so we validate the value is a safe integer before interpolating.
                safe_tenant_id = int(tenant.id)
                safe_db_name = f"tenant_{safe_tenant_id}"
                conn.execute(text(f"CREATE DATABASE {safe_db_name}"))
                logger.info(f"Created database {safe_db_name}")
        # Now create tables in the tenant DB
        tenant_engine = create_engine(tenant_db_url)
        logger.info(
            f"Tables to be created for tenant {tenant.id}: {TenantBase.metadata.tables.keys()}"
        )
        try:
            # Create tenant database tables
            # Note: For tenant databases, metadata.create_all is still used since
            # databases are created dynamically and need immediate schema setup
            TenantBase.metadata.create_all(bind=tenant_engine)
            logger.info(f"Tables created for tenant {tenant.id}")

            # Patch any missing columns added by alembic migrations after
            # the tenant DB was first created (metadata.create_all does not
            # alter existing tables). See ensure_tenant_required_columns.
            ensure_tenant_required_columns(tenant_db_url, tenant.id)

            # Create gamification tables for this tenant
            create_gamification_tables(tenant_db_url)

        except Exception as e:
            logger.error(f"Error creating tables for tenant {tenant.id}: {str(e)}")

        # Note: User sync is deferred until after DB_INIT_PHASE to ensure proper encryption

    # Create session
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    try:
        # Seed default supported currencies if none exist for this tenant
        from core.models.models import SupportedCurrency

        existing_currencies = db.query(SupportedCurrency).count()
        if existing_currencies == 0:
            default_currencies = [
                {
                    "code": "USD",
                    "name": "US Dollar",
                    "symbol": "$",
                    "decimal_places": 2,
                },
                {"code": "EUR", "name": "Euro", "symbol": "€", "decimal_places": 2},
                {
                    "code": "GBP",
                    "name": "British Pound",
                    "symbol": "£",
                    "decimal_places": 2,
                },
                {
                    "code": "CAD",
                    "name": "Canadian Dollar",
                    "symbol": "C$",
                    "decimal_places": 2,
                },
                {
                    "code": "AUD",
                    "name": "Australian Dollar",
                    "symbol": "A$",
                    "decimal_places": 2,
                },
                {
                    "code": "JPY",
                    "name": "Japanese Yen",
                    "symbol": "¥",
                    "decimal_places": 0,
                },
                {
                    "code": "CHF",
                    "name": "Swiss Franc",
                    "symbol": "CHF",
                    "decimal_places": 2,
                },
                {
                    "code": "CNY",
                    "name": "Chinese Yuan",
                    "symbol": "¥",
                    "decimal_places": 2,
                },
                {
                    "code": "INR",
                    "name": "Indian Rupee",
                    "symbol": "₹",
                    "decimal_places": 2,
                },
                {
                    "code": "BRL",
                    "name": "Brazilian Real",
                    "symbol": "R$",
                    "decimal_places": 2,
                },
            ]
            for currency in default_currencies:
                db.add(
                    SupportedCurrency(
                        code=currency["code"],
                        name=currency["name"],
                        symbol=currency["symbol"],
                        decimal_places=currency["decimal_places"],
                        is_active=True,
                    )
                )
            db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Error initializing database: {str(e)}")
        raise e
    finally:
        db.close()

    # Initialize achievements for all tenant databases
    logger.info("Initializing achievements for all tenants...")
    for tenant in tenants:
        try:
            logger.info(f"Initializing achievements for tenant {tenant.id}...")
            tenant_session = tenant_db_manager.get_tenant_session(tenant.id)
            tenant_db = tenant_session()

            try:
                from core.services.achievement_engine import AchievementEngine

                achievement_engine = AchievementEngine(tenant_db)
                success = achievement_engine.initialize_achievements()
                if success:
                    logger.info(
                        f"Successfully initialized achievements for tenant {tenant.id}"
                    )
                else:
                    logger.error(
                        f"Failed to initialize achievements for tenant {tenant.id}"
                    )
            finally:
                tenant_db.close()

        except Exception as e:
            logger.error(
                f"Failed to initialize achievements for tenant {tenant.id}: {str(e)}"
            )

    # Reset users.id sequences for all tenant DBs
    reset_all_users_id_sequences()

    logger.info("Database initialized successfully with sample data.")

    # Clear the database initialization phase flag BEFORE syncing users
    # This ensures user data is encrypted properly
    os.environ["DB_INIT_PHASE"] = "false"

    # Generate encryption keys for all tenants
    logger.info("Generating encryption keys for all tenants...")
    try:
        from core.services.key_management_service import KeyManagementService

        key_management = KeyManagementService()

        for tenant in tenants:
            try:
                # Any existing row, active or not, means data may already be
                # encrypted under it: never generate over it.
                if not key_management.has_tenant_key(tenant.id):
                    logger.info(f"Generating encryption key for tenant {tenant.id}...")
                    key_management.generate_tenant_key(tenant.id)
                    logger.info(f"Generated encryption key for tenant {tenant.id}")
                else:
                    logger.info(f"Encryption key already exists for tenant {tenant.id}")
            except Exception as e:
                logger.error(
                    f"Failed to generate encryption key for tenant {tenant.id}: {str(e)}"
                )
    except Exception as e:
        logger.error(f"Failed to initialize encryption keys: {str(e)}")

    # Re-sync users with encryption enabled to ensure proper encryption
    logger.info("Re-syncing users with encryption enabled...")
    for tenant in tenants:
        try:
            sync_users_to_tenant_db(tenant.id)
            logger.info(f"Re-synced users for tenant {tenant.id} with encryption")
        except Exception as e:
            logger.error(f"Failed to re-sync users for tenant {tenant.id}: {str(e)}")


if __name__ == "__main__":
    init_db()
