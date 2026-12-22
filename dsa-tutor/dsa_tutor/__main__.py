import argparse
import socket
import sys
import threading
import webbrowser

import uvicorn

from .main import PORT, create_app


def main():
    parser = argparse.ArgumentParser(prog="dsa-tutor")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    options = parser.parse_args()

    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", options.port)) == 0:
            sys.exit(f"Port {options.port} is already in use. DSA Tutor may already be running: "
                     f"open http://127.0.0.1:{options.port}, or start with --port {options.port + 1}")
    url = f"http://127.0.0.1:{options.port}"
    print(f"DSA Tutor is running at {url}\nPress Ctrl+C to stop.")
    if not options.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=options.port, log_level="warning")


if __name__ == "__main__":
    main()
