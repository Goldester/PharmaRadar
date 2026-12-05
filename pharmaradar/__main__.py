"""One process and one loopback listener. No remote service required."""

import argparse
import multiprocessing
import socket
import threading
import webbrowser


def main():
    multiprocessing.freeze_support()
    import uvicorn
    from .api import create_app

    parser = argparse.ArgumentParser(prog="pharmaradar")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--demo", action="store_true", help="Открыть отдельный синтетический демопрофиль")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.demo:
        from .demo_profile import prepare_demo
        try:
            prepare_demo()
        except Exception as exc:
            parser.error("Не удалось открыть демопрофиль: " + str(exc))
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", args.port))
            sock.listen(64)
        except OSError:
            raise SystemExit("Порт занят. Запусти без --port для автоматического выбора.") from None
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(),
                host="127.0.0.1",
                port=port,
                access_log=False,
                proxy_headers=False,
                log_level="warning",
                server_header=False,
            )
        )
        print("PharmaRadar", url, flush=True)
        if not args.no_browser:
            threading.Timer(0.4, webbrowser.open, args=(url,)).start()
        server.run(sockets=[sock])


if __name__ == "__main__":
    main()
