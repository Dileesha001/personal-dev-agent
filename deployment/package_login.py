"""Package only reviewed public login assets; never include runtime state."""
import argparse
import json
from pathlib import Path
import shutil


def package(outputs, destination):
    values = {item["OutputKey"]: item["OutputValue"] for item in outputs}
    config = {"domain": values["AuthDomain"], "clientId": values["ClientId"]}
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).resolve().parent
    web = here.parent / "personal_dev_agent" / "web"
    for source, target in ((here / "login.html", "index.html"), (here / "login.js", "login.js"),
                           (web / "style.css", "style.css"), (web / "hosted-auth.js", "hosted-auth.js")):
        shutil.copyfile(source, destination / target)
    (destination / "auth-config.json").write_text(json.dumps(config), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outputs", type=Path, required=True)
    parser.add_argument("--destination", type=Path, default=Path(".setup-temp/login-assets"))
    args = parser.parse_args()
    document = json.loads(args.outputs.read_text(encoding="utf-8-sig"))
    package(document["Outputs"], args.destination)


if __name__ == "__main__":
    main()
