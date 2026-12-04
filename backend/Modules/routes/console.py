from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, HTMLResponse
from Modules.services.vnc_service import VNCService
from Modules.services.vm_service import VMService
from urllib.parse import quote
import os

router = APIRouter()

PROXMOX_HOST = os.getenv('PROXMOX_HOST', 'pve.home.lab')
PROXMOX_PORT = os.getenv('PROXMOX_PORT', '8006')

def get_vnc_service():
    from main import log_file
    return VNCService(log_file=log_file)

@router.post("/console/{node}/{vmid}/vncproxy")
async def create_console_session(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VNCService = Depends(get_vnc_service),
):
    """
    Start a WebSocket VNC session for the in-app console (frontend ConsolePage).
    The browser then connects to /ws/console/{node}/{vmid} (main.py) with this port and
    vncticket; the backend relays to Proxmox's vncwebsocket with the PVEAuthCookie, so the
    browser never needs a Proxmox cookie of its own. The vncticket is also the VNC password.
    """
    data = await run_in_threadpool(svc.get_vnc_proxy, node, vmid, csrf_token, ticket, True)
    return {"port": str(data.get("port", "")), "ticket": data.get("ticket", "")}


# Legacy: redirect to Proxmox's own noVNC page. It only works if the browser is also logged in
# to the Proxmox web UI (it needs a PVEAuthCookie for the Proxmox host, which this app can't set
# from localhost), otherwise noVNC shows "401: No ticket". The UI no longer uses it.
@router.get("/console/{node}/{vmid}")
async def get_console(
    node: str,
    vmid: int,
    csrf_token: str,
    ticket: str,
    svc: VNCService = Depends(get_vnc_service),
):
    """
    Redirects to Proxmox web interface VNC console.
    This provides direct console access without WebSocket proxying.
    """
    # get_vnc_proxy now raises HTTPException if it can't get a ticket
    vnc_data   = svc.get_vnc_proxy(node, vmid, csrf_token, ticket)
    vnc_ticket = vnc_data.get("ticket", "")

    # Get VM info for the URL (simple approach without logging)
    vm_name = f"VM{vmid}"  # Default fallback

    try:
        # Try to get actual VM name
        import requests
        from urllib.parse import unquote
        ticket_decoded = unquote(ticket)

        session = requests.Session()
        session.verify = False
        session.cookies.set("PVEAuthCookie", ticket_decoded)

        config_url = f"https://pve.home.lab:8006/api2/json/nodes/{node}/qemu/{vmid}/config"
        response = session.get(config_url)

        if response.status_code == 200:
            vm_config = response.json().get("data", {})
            vm_name = vm_config.get("name", f"VM{vmid}")
    except:
        pass  # Use default if anything fails

    # Try to get Proxmox IP from environment or use hostname
    proxmox_ip = os.getenv('PROXMOX_IP')
    if proxmox_ip:
        console_host = f"{proxmox_ip}:{PROXMOX_PORT}"
    else:
        console_host = f"{PROXMOX_HOST}:{PROXMOX_PORT}"

    # Construct Proxmox web interface URL (HTTP, not HTTPS)
    # vncticket must be URL-encoded — it contains colons and other special chars
    console_url = (
        f"http://{console_host}/?console=kvm&novnc=1"
        f"&vmid={vmid}&vmname={quote(vm_name, safe='')}&node={node}"
        f"&resize=off&cmd=&vncticket={quote(vnc_ticket, safe='')}"
    )

    # Redirect to Proxmox web interface
    return RedirectResponse(url=console_url, status_code=302)
