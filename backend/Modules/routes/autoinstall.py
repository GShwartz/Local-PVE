"""
Unattended install routes.

GET /autoinstall/s/{token}/{file}   the answer file a new VM downloads (Debian preseed). No sign-in: the VM has
                                    none. The 128-bit token is random per VM and expires after 6 h (or when the
                                    VM is deleted); the file holds a password HASH, never the password.
GET /autoinstall/describe?name=     what the OS catalog makes of a file name (for an ISO about to be uploaded).
GET /autoinstall/installers         installer descriptions for the Create VM form, the URL a VM would use to
                                    reach this server, and whether seed CDs can be built here.
"""
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from Modules.logger import init_logger
from Modules.services import seed_iso
from Modules.services.autoinstall_service import autoinstall_base_url, get_http_seed
from Modules.services.os_catalog import describe_iso, installers_info

router = APIRouter()
logger = init_logger(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "local-pve.log"), __name__)

_TOKEN = re.compile(r"^[0-9a-f]{32}$")
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@router.get("/autoinstall/s/{token}/{name}")
async def get_seed_file(token: str, name: str, request: Request):
    if not _TOKEN.match(token) or not _FILE.match(name):
        raise HTTPException(status_code=404, detail="Not found")
    client = request.client.host if request.client else "?"
    data = get_http_seed(token, name, client)
    if data is None:
        logger.warning(f"Autoinstall seed {name} requested with an unknown or expired token from {client}")
        raise HTTPException(status_code=404, detail="Not found")
    logger.info(f"Autoinstall seed {name} served to {client} (token {token[:6]}…)")
    return Response(content=data, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"})


@router.get("/autoinstall/describe")
async def describe(name: str):
    """What the OS catalog makes of a file name (the Create VM form asks before uploading a new ISO)."""
    if not name or len(name) > 255:
        raise HTTPException(status_code=400, detail="Give a file name.")
    return describe_iso(name)


@router.get("/autoinstall/installers")
async def list_installers():
    url = autoinstall_base_url()
    info = installers_info()
    for v in info.values():
        if "requirements" in v:
            v["requirements"] = v["requirements"].replace("{url}", url or "this server")
    return {"installers": info, "http_base_url": url, "seed_iso_available": seed_iso.available()}
