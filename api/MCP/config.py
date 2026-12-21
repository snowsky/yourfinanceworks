"""
Configuration for the Invoice Application MCP Server
"""
import os
from typing import Optional

class MCPConfig:
    """Configuration settings for the MCP server"""
    
    # API Base URL - can be configured via environment variable
    API_BASE_URL: str = os.getenv("INVOICE_API_BASE_URL", "http://localhost:8000/api/v1")
    
    # Authentication settings
    DEFAULT_EMAIL: Optional[str] = os.getenv("INVOICE_API_EMAIL")
    DEFAULT_PASSWORD: Optional[str] = os.getenv("INVOICE_API_PASSWORD")
    
    # Optional: keep the login token between runs. Off by default; when on, it is
    # written to a private (0600) file in TOKEN_DIR, one file per API host and user.
    PERSIST_TOKEN: bool = os.getenv("MCP_PERSIST_TOKEN", "").strip().lower() in ("1", "true", "yes")
    TOKEN_DIR: str = os.getenv("MCP_TOKEN_DIR", os.path.join(os.path.expanduser("~"), ".cache", "yfw-mcp"))

    # Uploads may only read files from this folder. Unset means uploads are off.
    UPLOAD_DIR: Optional[str] = os.getenv("MCP_UPLOAD_DIR") or None
    MAX_UPLOAD_BYTES: int = int(os.getenv("MCP_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))
    
    # Request timeouts
    REQUEST_TIMEOUT: int = int(os.getenv("REQUEST_TIMEOUT", "30"))
    
    # Pagination defaults
    DEFAULT_PAGE_SIZE: int = int(os.getenv("DEFAULT_PAGE_SIZE", "100"))
    MAX_PAGE_SIZE: int = int(os.getenv("MAX_PAGE_SIZE", "1000"))
    
    # Token expiration buffer (minutes)
    TOKEN_BUFFER_MINUTES: int = 5

# Global config instance
config = MCPConfig()


def write_tools_enabled() -> bool:
    """Write, delete and admin tools are only exposed when this is explicitly switched on."""
    return os.getenv("MCP_ENABLE_WRITE_TOOLS", "").strip().lower() in ("1", "true", "yes") 