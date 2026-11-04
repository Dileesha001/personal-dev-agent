"""Package the hosted offline chat frontend with reviewed Cognito login support."""
import json
from pathlib import Path
import shutil


def package(destination, *, domain, client_id):
    source = Path(__file__).resolve().parents[1] / "personal_dev_agent" / "web"
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    page = (source / "index.html").read_text(encoding="utf-8")
    page = page.replace('<script src="/app.js" defer>',
                        '<script src="/hosted-auth.js" defer></script><script src="/app.js" defer>')
    (destination / "index.html").write_text(page, encoding="utf-8")
    for name in ("app.js", "style.css", "hosted-auth.js", "live-chat.js"):
        shutil.copyfile(source / name, destination / name)
    (destination / "auth-config.json").write_text(json.dumps({"domain": domain, "clientId": client_id}), encoding="utf-8")


if __name__ == "__main__":
    package(".setup-temp/application-assets",
        domain="https://personal-dev-agent-login-145305170734.auth.ap-southeast-2.amazoncognito.com",
        client_id="4uv77n7kjg6qg8ofdj3muc23s")
