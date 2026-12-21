"""
Authentication client for Invoice API MCP integration
"""
import base64
import hashlib
import json
import os
from typing import Optional, Dict, Any
import httpx
from datetime import datetime, timedelta, timezone

from .config import config


def _token_expiry(token: str) -> Optional[datetime]:
    """The 'exp' of a JWT, read without verifying it (the API verifies it on every request)."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
        return datetime.fromtimestamp(float(exp), tz=timezone.utc) if exp else None
    except (IndexError, ValueError, TypeError, json.JSONDecodeError):
        return None


class AuthenticationError(Exception):
    """Raised when authentication fails"""
    pass


class InvoiceAPIAuthClient:
    """Handles authentication with the Invoice API"""
    
    def __init__(self, base_url: str = None, email: str = None, password: str = None):
        self.base_url = base_url or config.API_BASE_URL
        self.email = email or config.DEFAULT_EMAIL
        self.password = password or config.DEFAULT_PASSWORD
        self._token: Optional[str] = None
        self._token_expires: Optional[datetime] = None
        self._client = httpx.AsyncClient(timeout=config.REQUEST_TIMEOUT)
    
    def _token_file(self) -> str:
        """One file per API host and user, so switching either never reuses another login."""
        who = hashlib.sha256(f"{self.base_url.rstrip('/')}\n{(self.email or '').lower()}".encode()).hexdigest()[:24]
        return os.path.join(config.TOKEN_DIR, f"token-{who}.json")

    async def _load_token_from_file(self) -> bool:
        """Load a saved token, only if saving is switched on and the file is ours and private."""
        if not config.PERSIST_TOKEN:
            return False
        path = self._token_file()
        try:
            st = os.stat(path)
            if st.st_mode & 0o077 or (hasattr(os, "getuid") and st.st_uid != os.getuid()):
                return False  # readable by others, or not ours: do not trust it
            with open(path, "r") as f:
                data = json.load(f)
            if data.get("base_url") != self.base_url.rstrip("/") or (data.get("email") or "").lower() != (self.email or "").lower():
                return False
            token = data.get("token")
            expires = _token_expiry(token) if token else None
            if token and expires and expires > datetime.now(timezone.utc) + timedelta(minutes=config.TOKEN_BUFFER_MINUTES):
                self._token, self._token_expires = token, expires
                return True
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass  # a missing or damaged file just means logging in again
        return False

    async def _save_token_to_file(self):
        """Save the token for the next run, only if switched on: private directory, 0600 file."""
        if not config.PERSIST_TOKEN or not self._token:
            return
        try:
            if not os.path.isdir(config.TOKEN_DIR):
                os.makedirs(config.TOKEN_DIR, mode=0o700)  # a folder we create is private to us
            path = self._token_file()
            tmp = f"{path}.{os.getpid()}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"token": self._token, "base_url": self.base_url.rstrip("/"), "email": (self.email or "").lower()}, f)
            os.replace(tmp, path)
        except OSError:
            pass  # saving is a convenience, never a reason to fail

    async def _authenticate(self) -> str:
        """Authenticate with the API and get access token"""
        if not self.email or not self.password:
            raise AuthenticationError("Email and password must be provided for authentication")
        
        try:
            response = await self._client.post(
                f"{self.base_url}/auth/login",
                json={
                    "email": self.email,
                    "password": self.password
                }
            )
            response.raise_for_status()
            
            data = response.json()
            self._token = data["access_token"]
            
            # Use the token's own expiry; assume 30 minutes only if it cannot be read
            self._token_expires = _token_expiry(self._token) or (
                datetime.now(timezone.utc) + timedelta(minutes=30 - config.TOKEN_BUFFER_MINUTES)
            )
            
            await self._save_token_to_file()
            return self._token
            
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                raise AuthenticationError("Invalid credentials")
            raise AuthenticationError(f"Authentication failed: {e}")
        except Exception as e:
            raise AuthenticationError(f"Authentication error: {e}")
    
    async def get_valid_token(self) -> str:
        """Get a valid access token, authenticating if necessary"""
        # Try to load existing token
        if not self._token:
            await self._load_token_from_file()
        
        # Check if current token is valid
        if self._token and self._token_expires and self._token_expires > datetime.now(timezone.utc):
            return self._token
        
        # Need to authenticate
        return await self._authenticate()
    
    async def get_auth_headers(self) -> Dict[str, str]:
        """Get headers with valid authentication token"""
        token = await self.get_valid_token()
        return {"Authorization": f"Bearer {token}"}
    
    async def close(self):
        """Close the HTTP client"""
        await self._client.aclose()
    
    async def __aenter__(self):
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close() 