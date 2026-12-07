"""Optional zero-cost phone access helpers for Tailscale Serve and Cloudflare Tunnel."""
import re
import shutil
from urllib.parse import urlsplit

from personal_dev_agent.config import ConfigurationError


_TUNNEL_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
_NETLOC_RE = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?", re.ASCII)


def _validate_port(port: int) -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConfigurationError("Tunnel port must be an integer between 1 and 65535")
    return port


def validate_remote_origin(origin: str) -> dict:
    """Validate an exact HTTPS remote origin and classify its tunnel provider."""
    try:
        if (not isinstance(origin, str) or len(origin) > 256 or origin != origin.lower()
                or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in origin)):
            raise ValueError
        parsed = urlsplit(origin)
        port = parsed.port
        if (parsed.scheme != "https" or parsed.path or parsed.query or parsed.fragment
                or parsed.username is not None or parsed.password is not None
                or not parsed.hostname or port == 0 or (port is not None and not 1 <= port <= 65535)
                or not _NETLOC_RE.fullmatch(parsed.netloc)
                or origin != f"{parsed.scheme}://{parsed.netloc}"):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ConfigurationError("Remote origin must be an exact HTTPS origin without a path") from None
    host = parsed.netloc
    hostname = parsed.hostname or ""
    if hostname.endswith(".ts.net"):
        provider = "tailscale"
    elif hostname.endswith(".trycloudflare.com") or hostname.endswith(".cfargotunnel.com"):
        provider = "cloudflare"
    else:
        provider = "custom"
    return {"origin": origin, "host": host, "provider": provider}


def detect_tunnel_tools() -> dict[str, bool]:
    """Check whether free tailscale or cloudflared binaries are available locally."""
    return {
        "tailscale": shutil.which("tailscale") is not None,
        "cloudflared": shutil.which("cloudflared") is not None,
    }


def build_tailscale_command(port: int = 8765) -> list[str]:
    """Return the exact loopback-to-HTTPS Tailscale Serve command."""
    checked = _validate_port(port)
    return ["tailscale", "serve", "--bg", f"http://127.0.0.1:{checked}"]


def build_cloudflare_command(port: int = 8765, *, tunnel_name: str | None = None) -> list[str]:
    """Return the exact loopback-to-HTTPS Cloudflare Tunnel command."""
    checked = _validate_port(port)
    if tunnel_name is not None:
        if not isinstance(tunnel_name, str) or not _TUNNEL_NAME_RE.fullmatch(tunnel_name):
            raise ConfigurationError("Cloudflare tunnel name must match [A-Za-z0-9._-]{1,64}")
        return ["cloudflared", "tunnel", "run", "--url", f"http://127.0.0.1:{checked}", tunnel_name]
    return ["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{checked}"]


def remote_access_status(*, remote_origin: str = "", port: int = 8765) -> dict:
    """Summarize optional remote phone access status without leaking local secrets."""
    tools = detect_tunnel_tools()
    checked_port = _validate_port(port)
    commands = {
        "tailscale": build_tailscale_command(checked_port),
        "cloudflare": build_cloudflare_command(checked_port),
    }
    if not remote_origin:
        return {
            "enabled": False,
            "remote_origin": "",
            "provider": None,
            "owner_login_required": True,
            "loopback_only": True,
            "commands": commands,
            "tools": tools,
        }
    validated = validate_remote_origin(remote_origin)
    return {
        "enabled": True,
        "remote_origin": validated["origin"],
        "provider": validated["provider"],
        "owner_login_required": True,
        "loopback_only": True,
        "commands": commands,
        "tools": tools,
    }
