"""Entry point for running the local GradeDesk core backend server."""
import argparse
import json
import multiprocessing
import os
import socket
import sys
import uvicorn

from server.app import create_app


def _bind_socket(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
    sock.set_inheritable(True)
    return sock


def main(argv: list[str] | None = None):
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description='GradeDesk Local Core HTTP Backend')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--data-dir', default=None)
    parser.add_argument('--token', default=os.environ.get('GRADEDESK_SERVER_TOKEN'))
    args = parser.parse_args(argv)

    sock = _bind_socket(args.host, args.port)
    actual_host, actual_port = sock.getsockname()[:2]
    app = create_app(data_dir=args.data_dir, token=args.token)

    # Emit one machine-readable readiness line for the Tauri parent process.
    print(json.dumps({'ready': True, 'host': actual_host, 'port': actual_port}), flush=True)

    config = uvicorn.Config(app, host=actual_host, port=actual_port, log_level='warning', access_log=False)
    server = uvicorn.Server(config)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()


if __name__ == '__main__':
    main(sys.argv[1:])
