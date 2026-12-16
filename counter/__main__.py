"""Process entry point; factory secrets are never accepted by this app."""

import os
import sys

from .env import load
from .server import build_app, serve


def main():
    if os.environ.get("FACTORY_TOKEN") or os.environ.get("REGISTRATION_SECRET"):
        sys.stderr.write("factory and registration secrets are not accepted by this service\n")
        return 2
    config = load()
    app = build_app()
    server = serve(app, config.bind, config.port)
    sys.stdout.write("BIND=%s\nPORT=%s\n" % (config.bind, server.server_address[1]))
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
