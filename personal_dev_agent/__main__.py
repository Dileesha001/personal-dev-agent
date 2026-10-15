import argparse

from personal_dev_agent.agent.loop import reply


def main():
    parser = argparse.ArgumentParser(description="Offline agent smoke test")
    parser.add_argument("--message", default="Hello")
    args = parser.parse_args()
    print(reply(args.message))


if __name__ == "__main__":
    main()
