"""
JWT Authentication Helper for Test Scripts

Provides reusable functions for JWT authentication in test/utility scripts.
"""
import httpx
from typing import Optional


class JWTAuth:
    """Helper class for JWT authentication in scripts."""
    
    def __init__(self, base_url: str = "http://localhost:8000"):
        self.base_url = base_url
        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
    
    async def login(self, email: str, password: str) -> dict:
        """
        Login and store JWT tokens.
        
        Args:
            email: User email
            password: User password
        
        Returns:
            Token response dict with access_token and refresh_token
        
        Raises:
            httpx.HTTPStatusError: If login fails
        """
        async with httpx.AsyncClient() as client:
            
            response = await client.post(
                f"{self.base_url}/auth/login",
                json={"email": email, "password": password}
            )
            response.raise_for_status()
            
            tokens = response.json()
            self.access_token = tokens["access_token"]
            self.refresh_token = tokens["refresh_token"]
            
            return tokens
    
    async def refresh(self) -> dict:
        """
        Refresh access token using refresh token.
        
        Returns:
            Token response dict with new access_token
        
        Raises:
            ValueError: If no refresh token available
            httpx.HTTPStatusError: If refresh fails
        """
        if not self.refresh_token:
            raise ValueError("No refresh token available. Login first.")
        
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.base_url}/auth/refresh",
                json={"refresh_token": self.refresh_token}
            )
            response.raise_for_status()
            
            tokens = response.json()
            self.access_token = tokens["access_token"]
            
            return tokens
    
    def get_headers(self) -> dict:
        """
        Get Authorization headers for authenticated requests.
        
        Returns:
            Dict with Authorization header
        
        Raises:
            ValueError: If no access token available
        """
        if not self.access_token:
            raise ValueError("No access token available. Login first.")
        
        return {"Authorization": f"Bearer {self.access_token}"}
    
    async def authenticated_request(
        self,
        method: str,
        path: str,
        **kwargs
    ) -> httpx.Response:
        """
        Make an authenticated request with automatic token refresh on 401.
        
        Args:
            method: HTTP method (GET, POST, etc.)
            path: API path (e.g., "/activities")
            **kwargs: Additional arguments for httpx request
        
        Returns:
            httpx.Response object
        
        Raises:
            ValueError: If not logged in
            httpx.HTTPStatusError: If request fails after retry
        """
        if not self.access_token:
            raise ValueError("Not logged in. Call login() first.")
        
        url = f"{self.base_url}{path}"
        
        async with httpx.AsyncClient() as client:
            # Add auth headers
            headers = kwargs.pop("headers", {})
            headers.update(self.get_headers())
            
            # Make request
            response = await client.request(method, url, headers=headers, **kwargs)
            
            # If 401, try refreshing token and retry once
            if response.status_code == 401 and self.refresh_token:
                print("🔄 Access token expired. Refreshing...")
                await self.refresh()
                
                # Retry with new token
                headers.update(self.get_headers())
                response = await client.request(method, url, headers=headers, **kwargs)
            
            return response


# Synchronous version for non-async scripts
def login_sync(email: str, password: str, base_url: str = "http://localhost:8000") -> dict:
    """
    Synchronous login function.
    
    Args:
        email: User email
        password: User password
        base_url: API base URL
    
    Returns:
        Token response dict
    """
    response = httpx.post(
        f"{base_url}/auth/login",
        json={"email": email, "password": password}
    )
    response.raise_for_status()
    return response.json()


def get_auth_headers(access_token: str) -> dict:
    """
    Get Authorization headers from access token.
    
    Args:
        access_token: JWT access token
    
    Returns:
        Dict with Authorization header
    """
    return {"Authorization": f"Bearer {access_token}"}


# Example usage in scripts:
"""
# Async example
async def main():
    auth = JWTAuth()
    await auth.login("admin@university.edu", "password123")
    
    # Make authenticated request
    response = await auth.authenticated_request("GET", "/auth/me")
    print(response.json())

# Sync example
tokens = login_sync("admin@university.edu", "password123")
headers = get_auth_headers(tokens["access_token"])

response = httpx.get(
    "http://localhost:8000/auth/me",
    headers=headers
)
"""
