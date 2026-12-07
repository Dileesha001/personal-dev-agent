"""Entry point for the local JARVIS voice service (`python -m personal_dev_agent.voice`)."""
import argparse
import os

from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.voice.service import create_default_voice_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local JARVIS loopback voice service")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--core-url", default="http://127.0.0.1:8765")
    args = parser.parse_args()
    try:
        load_settings()
    except ConfigurationError as error:
        parser.exit(2, f"Configuration error: {error}\n")
    server = create_default_voice_server(
        port=args.port,
        core_url=args.core_url,
        owner_secret=os.environ.get("AGENT_OWNER_SECRET"),
    )
    print(f"JARVIS voice service listening on {server.url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
