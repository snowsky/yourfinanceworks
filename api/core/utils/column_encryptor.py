"""
SQLAlchemy Column Encryptor for transparent database encryption.

This module provides custom SQLAlchemy TypeDecorator classes that automatically
encrypt and decrypt data when storing/retrieving from PostgreSQL databases.
"""

import base64
import binascii
import json
import logging
from typing import Any, Optional, Dict
from sqlalchemy import TypeDecorator, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect

from core.services.encryption_service import get_encryption_service
from core.exceptions.encryption_exceptions import EncryptionError, DecryptionError
from core.models.database import get_tenant_context
from encryption_config import EncryptionConfig

logger = logging.getLogger(__name__)


# Ciphertext is base64(12-byte nonce + ciphertext + 16-byte GCM tag).
_MIN_CIPHERTEXT_BYTES = 12 + 16 + 1


def is_ciphertext_shaped(value: Any) -> bool:
    """True when value has the exact shape this module's ciphertext has."""
    if not isinstance(value, str) or len(value) < 38:
        return False
    padded = value + "=" * (-len(value) % 4)
    try:
        raw = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) >= _MIN_CIPHERTEXT_BYTES


# Set on each tenant database engine's dialect by TenantDatabaseManager.
TENANT_DIALECT_ATTR = "yfw_tenant_id"


def _tenant_for(dialect: Any) -> Optional[int]:
    """Tenant whose key protects this database.

    A tenant engine carries its tenant id, so values are always encrypted and
    decrypted with the key of the database they live in, even when code opens
    another tenant's database (super-admin, user sync, join approval). Other
    engines (tests, SQLite export/import) fall back to the request context.
    """
    tenant_id = getattr(dialect, TENANT_DIALECT_ATTR, None)
    return tenant_id if tenant_id is not None else get_tenant_context()


def _decrypts_under_tenant(value: str, tenant_id: int) -> bool:
    """True when value is ciphertext made with this tenant's key (GCM tag checks)."""
    try:
        get_encryption_service().decrypt_data(value, tenant_id)
        return True
    except Exception:
        return False


class EncryptedColumn(TypeDecorator):
    """
    SQLAlchemy TypeDecorator for transparent string data encryption.
    
    This column type automatically encrypts data before storing in the database
    and decrypts it when retrieving. It uses the tenant context to determine
    which encryption key to use.
    
    Usage:
        class User(Base):
            email = Column(EncryptedColumn(), nullable=False, unique=True)
            first_name = Column(EncryptedColumn(), nullable=True)
    """
    
    impl = Text  # Use Text to store base64 encoded encrypted data
    cache_ok = True
    
    def __init__(self, *args, **kwargs):
        """Initialize the encrypted column type."""
        # Don't pass column-level arguments to TypeDecorator
        super().__init__()
        # Don't cache config or service - check dynamically
        self.config = None
        self.encryption_service = None
        self._column_name = None  # Will be set by SQLAlchemy
    
    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        """
        Encrypt data before storing in database.
        
        Args:
            value: Plain text value to encrypt
            dialect: SQLAlchemy dialect (not used)
            
        Returns:
            Encrypted and base64 encoded string, or None if value is None/empty
        """
        if value is None or value == "":
            return value
        
        # Check encryption status dynamically
        config = EncryptionConfig()
        if not config.ENCRYPTION_ENABLED:
            return str(value) if value is not None else value
        
        # Skip encryption during database initialization to avoid hanging
        import os
        import threading
        current_thread = threading.current_thread()
        is_db_init = os.environ.get('DB_INIT_PHASE', 'false').lower() == 'true'
        
        if is_db_init and hasattr(current_thread, 'name') and 'MainThread' in current_thread.name:
            # During database initialization, just return the value unencrypted
            return str(value) if value is not None else value
        
        try:
            # Convert value to string if it isn't already
            str_value = str(value)
            
            # Get encryption service dynamically
            encryption_service = get_encryption_service()

            # Get current tenant context
            tenant_id = _tenant_for(dialect)
            if tenant_id is None:
                logger.error("No tenant context available for encryption")
                raise EncryptionError("Tenant context required for encryption")

            # Already this tenant's ciphertext (e.g. a copied row): store as-is.
            # Anything else, however base64-like, is plaintext and gets encrypted.
            if is_ciphertext_shaped(str_value) and _decrypts_under_tenant(str_value, tenant_id):
                return str_value
            
            # Encrypt the data
            encrypted_value = encryption_service.encrypt_data(str_value, tenant_id)
            
            logger.debug(f"Encrypted data for tenant {tenant_id}")
            return encrypted_value
            
        except Exception as e:
            logger.error(f"Failed to encrypt column data: {str(e)}")
            raise EncryptionError(f"Column encryption failed: {str(e)}")
    
    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[str]:
        """
        Decrypt data after retrieving from database.
        
        Args:
            value: Encrypted base64 encoded string from database
            dialect: SQLAlchemy dialect (not used)
            
        Returns:
            Decrypted plain text string, or None if value is None/empty
        """
        if value is None or value == "":
            return value
        
        # Check encryption status dynamically
        config = EncryptionConfig()
        if not config.ENCRYPTION_ENABLED:
            return value
        
        # Skip decryption during database initialization to avoid hanging
        import os
        import threading
        current_thread = threading.current_thread()
        is_db_init = os.environ.get('DB_INIT_PHASE', 'false').lower() == 'true'
        
        if is_db_init and hasattr(current_thread, 'name') and 'MainThread' in current_thread.name:
            # During database initialization, just return the value as-is
            return value
        
        # Get column context for better error reporting
        column_context = self._get_detailed_column_context()
        
        try:
            # Get current tenant context
            tenant_id = _tenant_for(dialect)
            if tenant_id is None:
                logger.warning(f"No tenant context available for decryption in {column_context}, treating as plain text")
                return value

            # Values that aren't ciphertext-shaped are legacy plaintext.
            if not is_ciphertext_shaped(value):
                return value

            encryption_service = get_encryption_service()
            return encryption_service.decrypt_data(value, tenant_id)

        except Exception as e:
            # Keep the stored value rather than returning None: a None read back
            # and saved would erase data that the right key could still recover.
            logger.error(
                f"DECRYPTION FAILED in {column_context} for tenant {_tenant_for(dialect)}: "
                f"{type(e).__name__}; returning the stored value unchanged"
            )
            return value

    def _get_column_context(self) -> str:
        """Get context information about which column is being processed."""
        try:
            import inspect
            frame = inspect.currentframe()
            # Go up the stack to find the model class and attribute
            for i in range(10):  # Look up to 10 frames
                frame = frame.f_back
                if frame is None:
                    break
                
                # Look for SQLAlchemy model context
                local_vars = frame.f_locals
                if 'self' in local_vars:
                    obj = local_vars['self']
                    if hasattr(obj, '__tablename__'):
                        return f"Table: {obj.__tablename__}, Class: {obj.__class__.__name__}"
                
                # Look for column name in the frame
                if 'key' in local_vars:
                    return f"Column key: {local_vars['key']}"
                    
            return "Unknown column context"
        except Exception:
            return "Context lookup failed"
    
    def _get_detailed_column_context(self) -> str:
        """Get detailed context information about which table/column is being processed."""
        try:
            import inspect
            frame = inspect.currentframe()
            table_name = "Unknown"
            column_name = "Unknown"
            record_id = "Unknown"
            
            # Go deeper in the stack to find more context
            for i in range(20):  # Look deeper in the stack
                frame = frame.f_back
                if frame is None:
                    break
                
                local_vars = frame.f_locals
                
                # Look for SQLAlchemy model instance
                if 'self' in local_vars:
                    obj = local_vars['self']
                    if hasattr(obj, '__tablename__'):
                        table_name = obj.__tablename__
                        if hasattr(obj, 'id') and obj.id:
                            record_id = str(obj.id)
                
                # Look for column name in various contexts
                if 'key' in local_vars and isinstance(local_vars['key'], str):
                    column_name = local_vars['key']
                elif 'column' in local_vars and hasattr(local_vars['column'], 'name'):
                    column_name = local_vars['column'].name
                elif 'attr' in local_vars and hasattr(local_vars['attr'], 'key'):
                    column_name = local_vars['attr'].key
                
                # Look for query context
                if 'query' in local_vars:
                    query = local_vars['query']
                    if hasattr(query, 'column_descriptions'):
                        try:
                            descriptions = query.column_descriptions
                            if descriptions and len(descriptions) > 0:
                                first_desc = descriptions[0]
                                if 'entity' in first_desc and hasattr(first_desc['entity'], '__tablename__'):
                                    table_name = first_desc['entity'].__tablename__
                        except:
                            pass
            
            return f"Table: {table_name}, Column: {column_name}, Record ID: {record_id}"
            
        except Exception as e:
            return f"Context lookup failed: {str(e)}"


class EncryptedJSON(TypeDecorator):
    """
    SQLAlchemy TypeDecorator for transparent JSON data encryption using PostgreSQL JSONB.
    
    This column type automatically encrypts JSON data before storing in the database
    and decrypts it when retrieving. The encrypted data is stored as a text field
    containing the base64 encoded encrypted JSON.
    
    Usage:
        class Invoice(Base):
            custom_fields = Column(EncryptedJSON(), nullable=True)
            analysis_result = Column(EncryptedJSON(), nullable=True)
    """
    
    impl = Text  # Store encrypted JSON as text
    cache_ok = True
    
    def __init__(self, *args, **kwargs):
        """Initialize the encrypted JSON column type."""
        # Don't pass column-level arguments to TypeDecorator
        super().__init__()
        # Don't cache config or service - check dynamically
        self.config = None
        self.encryption_service = None
    
    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        """
        Encrypt JSON data before storing in database.
        
        Args:
            value: Dictionary or JSON-serializable data to encrypt
            dialect: SQLAlchemy dialect (not used)
            
        Returns:
            Encrypted and base64 encoded JSON string, or None if value is None/empty
        """
        if value is None:
            return None
        
        # Handle empty dict/list
        if value == {} or value == []:
            return None
        
        # Check encryption status dynamically
        config = EncryptionConfig()
        if not config.ENCRYPTION_ENABLED:
            return json.dumps(value) if value is not None else None
        
        # Skip encryption during database initialization to avoid hanging
        import os
        import threading
        current_thread = threading.current_thread()
        is_db_init = os.environ.get('DB_INIT_PHASE', 'false').lower() == 'true'
        
        if is_db_init and hasattr(current_thread, 'name') and 'MainThread' in current_thread.name:
            # During database initialization, just return JSON as string
            return json.dumps(value) if value is not None else None
        
        try:
            # Get current tenant context
            tenant_id = _tenant_for(dialect)
            if tenant_id is None:
                logger.error("No tenant context available for JSON encryption")
                raise EncryptionError("Tenant context required for JSON encryption")
            
            # Already this tenant's ciphertext: store as-is.
            if isinstance(value, str) and is_ciphertext_shaped(value) and _decrypts_under_tenant(value, tenant_id):
                return value
            
            # Ensure value is a dictionary or list
            if not isinstance(value, (dict, list)):
                logger.warning(f"Converting non-dict/list value to dict: {type(value)}")
                # Try to convert to dict if it's a string that looks like JSON
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except json.JSONDecodeError:
                        # If it's not valid JSON, wrap it in a dict
                        value = {"value": value}
                else:
                    # Wrap other types in a dict
                    value = {"value": value}
            
            # Get encryption service dynamically
            encryption_service = get_encryption_service()
            
            # Encrypt the JSON data
            encrypted_value = encryption_service.encrypt_json(value, tenant_id)
            
            logger.debug(f"Encrypted JSON data for tenant {tenant_id}")
            return encrypted_value
            
        except Exception as e:
            logger.error(f"Failed to encrypt JSON column data: {str(e)}")
            raise EncryptionError(f"JSON column encryption failed: {str(e)}")
    
    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[Dict[str, Any]]:
        """
        Decrypt JSON data after retrieving from database.
        
        Args:
            value: Encrypted base64 encoded JSON string from database
            dialect: SQLAlchemy dialect (not used)
            
        Returns:
            Decrypted dictionary/list, or None if value is None/empty
        """
        if value is None or value == "":
            return None
        
        # Check encryption status dynamically
        config = EncryptionConfig()
        if not config.ENCRYPTION_ENABLED:
            try:
                return json.loads(value) if isinstance(value, str) else value
            except json.JSONDecodeError:
                logger.warning("Failed to parse JSON from unencrypted value")
                return value
        
        # Skip decryption during database initialization to avoid hanging
        import os
        import threading
        current_thread = threading.current_thread()
        is_db_init = os.environ.get('DB_INIT_PHASE', 'false').lower() == 'true'
        
        if is_db_init and hasattr(current_thread, 'name') and 'MainThread' in current_thread.name:
            # During database initialization, parse JSON from string
            try:
                return json.loads(value) if isinstance(value, str) else value
            except json.JSONDecodeError:
                logger.warning("Failed to parse JSON during startup")
                return value
        
        try:
            # Get current tenant context
            tenant_id = _tenant_for(dialect)
            if tenant_id is None:
                logger.warning("No tenant context available for JSON decryption, attempting to parse as plain JSON")
                try:
                    return json.loads(value) if isinstance(value, str) else value
                except json.JSONDecodeError:
                    logger.warning("Value is not valid JSON, returning None")
                    return None

            if not is_ciphertext_shaped(value):
                # Legacy plaintext JSON.
                try:
                    return json.loads(value) if isinstance(value, str) else value
                except json.JSONDecodeError:
                    return None

            encryption_service = get_encryption_service()
            return encryption_service.decrypt_json(value, tenant_id)

        except Exception as e:
            # Never modify the stored row from a read path; callers get None.
            logger.error(
                f"JSON DECRYPTION FAILED in {self._get_detailed_json_column_context()} "
                f"for tenant {_tenant_for(dialect)}: {type(e).__name__}"
            )
            return None

    def _get_column_context(self) -> str:
        """Get context information about which column is being processed."""
        try:
            import inspect
            frame = inspect.currentframe()
            # Go up the stack to find the model class and attribute
            for i in range(10):  # Look up to 10 frames
                frame = frame.f_back
                if frame is None:
                    break
                
                # Look for SQLAlchemy model context
                local_vars = frame.f_locals
                if 'self' in local_vars:
                    obj = local_vars['self']
                    if hasattr(obj, '__tablename__'):
                        return f"Table: {obj.__tablename__}, Class: {obj.__class__.__name__}"
                
                # Look for column name in the frame
                if 'key' in local_vars:
                    return f"Column key: {local_vars['key']}"
                    
            return "Unknown JSON column context"
        except Exception:
            return "JSON context lookup failed"
    
    def _get_detailed_json_column_context(self) -> str:
        """Get detailed context information about which JSON table/column is being processed."""
        try:
            import inspect
            frame = inspect.currentframe()
            table_name = "Unknown"
            column_name = "Unknown"
            record_id = "Unknown"
            
            # Go deeper in the stack to find more context
            for i in range(20):  # Look deeper in the stack
                frame = frame.f_back
                if frame is None:
                    break
                
                local_vars = frame.f_locals
                
                # Look for SQLAlchemy model instance
                if 'self' in local_vars:
                    obj = local_vars['self']
                    if hasattr(obj, '__tablename__'):
                        table_name = obj.__tablename__
                        if hasattr(obj, 'id') and obj.id:
                            record_id = str(obj.id)
                
                # Look for column name in various contexts
                if 'key' in local_vars and isinstance(local_vars['key'], str):
                    column_name = local_vars['key']
                elif 'column' in local_vars and hasattr(local_vars['column'], 'name'):
                    column_name = local_vars['column'].name
                elif 'attr' in local_vars and hasattr(local_vars['attr'], 'key'):
                    column_name = local_vars['attr'].key
            
            return f"JSON Table: {table_name}, Column: {column_name}, Record ID: {record_id}"
            
        except Exception as e:
            return f"JSON context lookup failed: {str(e)}"
    
def create_encrypted_string_column(length: Optional[int] = None, **kwargs) -> EncryptedColumn:
    """
    Create an encrypted string column with optional length constraint.
    
    Args:
        length: Maximum length for the original string (before encryption)
        **kwargs: Additional SQLAlchemy column arguments
        
    Returns:
        EncryptedColumn instance
        
    Note:
        Encrypted data will be longer than the original, so the actual database
        column will use Text type regardless of the length parameter.
    """
    if length:
        # Store length info for validation but use Text for storage
        kwargs['info'] = kwargs.get('info', {})
        kwargs['info']['original_max_length'] = length
    
    return EncryptedColumn(**kwargs)


def create_encrypted_json_column(**kwargs) -> EncryptedJSON:
    """
    Create an encrypted JSON column.
    
    Args:
        **kwargs: Additional SQLAlchemy column arguments
        
    Returns:
        EncryptedJSON instance
    """
    return EncryptedJSON(**kwargs)


# PostgreSQL-specific optimizations


class PostgreSQLEncryptedColumn(EncryptedColumn):
    """
    PostgreSQL-optimized encrypted column with additional features.
    
    This version includes PostgreSQL-specific optimizations such as:
    - Better handling of PostgreSQL-specific data types
    - Optimized storage for encrypted data
    - Support for PostgreSQL indexing strategies
    """
    
    def __init__(self, *args, **kwargs):
        """Initialize PostgreSQL-optimized encrypted column."""
        super().__init__(*args, **kwargs)
        # Add PostgreSQL-specific optimizations here if needed
    
    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        """PostgreSQL-optimized encryption with better performance."""
        # Use parent implementation but could add PostgreSQL-specific optimizations
        return super().process_bind_param(value, dialect)
    
    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[str]:
        """PostgreSQL-optimized decryption with better performance."""
        # Use parent implementation but could add PostgreSQL-specific optimizations
        return super().process_result_value(value, dialect)


class PostgreSQLEncryptedJSON(EncryptedJSON):
    """
    PostgreSQL-optimized encrypted JSON column.
    
    This version is specifically optimized for PostgreSQL JSONB operations
    while maintaining encryption capabilities.
    """
    
    def __init__(self, *args, **kwargs):
        """Initialize PostgreSQL-optimized encrypted JSON column."""
        super().__init__(*args, **kwargs)
        # Add PostgreSQL JSONB-specific optimizations here if needed
    
    def process_bind_param(self, value: Any, dialect: Dialect) -> Optional[str]:
        """PostgreSQL JSONB-optimized encryption."""
        # Use parent implementation but could add JSONB-specific optimizations
        return super().process_bind_param(value, dialect)
    
    def process_result_value(self, value: Any, dialect: Dialect) -> Optional[Dict[str, Any]]:
        """PostgreSQL JSONB-optimized decryption."""
        # Use parent implementation but could add JSONB-specific optimizations
        return super().process_result_value(value, dialect)


# Utility functions for migration and testing

def is_encrypted_data(value: str) -> bool:
    """
    Check if a string value appears to be encrypted data.
    
    Args:
        value: String to check
        
    Returns:
        True if the value appears to be base64 encoded encrypted data
    """
    if not isinstance(value, str) or len(value) < 20:
        return False
    
    try:
        import base64
        # Try to decode as base64
        decoded = base64.b64decode(value)
        # Encrypted data should have at least 12 bytes (nonce) + some ciphertext
        return len(decoded) >= 16
    except Exception:
        return False


def get_encryption_metadata(column_type) -> Dict[str, Any]:
    """
    Get metadata about an encrypted column type.
    
    Args:
        column_type: SQLAlchemy column type instance
        
    Returns:
        Dictionary with encryption metadata
    """
    metadata = {
        'is_encrypted': False,
        'encryption_type': None,
        'supports_indexing': False
    }
    
    if isinstance(column_type, (EncryptedColumn, PostgreSQLEncryptedColumn)):
        metadata.update({
            'is_encrypted': True,
            'encryption_type': 'string',
            'supports_indexing': False  # Encrypted data cannot be indexed directly
        })
    elif isinstance(column_type, (EncryptedJSON, PostgreSQLEncryptedJSON)):
        metadata.update({
            'is_encrypted': True,
            'encryption_type': 'json',
            'supports_indexing': False  # Encrypted JSON cannot be queried directly
        })
    
    return metadata