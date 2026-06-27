"""Entry point: ``python -m crosswalker``."""

import argparse
import threading
import webbrowser

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Crosswalker")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(f"http://localhost:{args.port}",)).start()

    uvicorn.run("crosswalker.app:app", host="127.0.0.1", port=args.port, reload=False)


if __name__ == "__main__":
    main()
