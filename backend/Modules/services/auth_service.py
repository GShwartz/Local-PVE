import requests
from fastapi import HTTPException, status
import logging
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from Modules.logger import init_logger


PROXMOX_BASE_URL = "https://pve.home.lab:8006/api2/json"

# Connect / read timeouts for the ticket call, so a Proxmox outage is noticed in seconds.
LOGIN_TIMEOUT = (5, 20)
# HTTP answers that mean "Proxmox can't answer right now" rather than "wrong password":
# gateway errors from a proxy in front, and pveproxy's own 595/596 (no route / connection error).
UNREACHABLE_STATUSES = {502, 503, 504, 595, 596}


class ProxmoxUnreachable(HTTPException):
    """Proxmox didn't answer the sign-in (connection error, timeout, gateway error). Not a password
    verdict: /login may then fall back to agents-only sign-in (app_auth_pure.py). A 401 never does."""

    def __init__(self, reason: str = "Proxmox is unreachable"):
        super().__init__(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=reason)


class AuthService:
    def __init__(self, log_file: str):
        self.session = requests.Session()
        self.session.verify = False

        self.log_file = log_file
        self.logger = init_logger(self.log_file, __name__)

    def login(self, username: str = None, password: str = None) -> dict:
        try:
            # Use provided credentials or get from environment
            if not username:
                username = "app@pve"  # Default username
            if not password:
                import os
                password = str(os.getenv('PROXMOX_PASSWORD'))
                if not password:
                    raise ValueError("No password provided and PROXMOX_PASSWORD not set")

            self.logger.info(f"Attempting login with username: {username}")
            try:
                response = self.session.post(
                    f"{PROXMOX_BASE_URL}/access/ticket",
                    data={"username": username, "password": password},
                    timeout=LOGIN_TIMEOUT,
                )
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                self.logger.error("Proxmox unreachable at login: %s", type(e).__name__)
                raise ProxmoxUnreachable()
            self.logger.info(f"Login response status code: {response.status_code}")
            if response.status_code in UNREACHABLE_STATUSES:
                self.logger.error("Proxmox unavailable at login: HTTP %s", response.status_code)
                raise ProxmoxUnreachable(f"Proxmox is unavailable (HTTP {response.status_code})")

            response.raise_for_status()
            self.logger.info("Login successful")

            data = response.json()["data"]
            self.session.cookies.set("PVEAuthCookie", data["ticket"])
            self.logger.info("Login successful for user: %s", username)
            return {"ticket": data["ticket"], "csrf_token": data["CSRFPreventionToken"]}
        
        except ProxmoxUnreachable:
            raise

        except requests.exceptions.HTTPError:
            self.logger.error("Login failed: %s", response.text)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Login failed: {response.text}"
            )
        
        except Exception as e:
            self.logger.error("Unexpected login error: %s", str(e))
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Internal server error"
            )
