import argparse

from personal_dev_agent.agent.loop import reply


def main():
    parser = argparse.ArgumentParser(description="Offline agent smoke test")
    parser.add_argument("--message", default="Hello")
    parser.add_argument("--web", action="store_true", help="Start the local browser interface")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.web:
        from personal_dev_agent.web.server import serve
        serve(args.port)
        return
    print(reply(args.message))


if __name__ == "__main__":
    main()
