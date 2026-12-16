"""Runtime configuration read only from the application environment."""

import os


class Config(object):
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        self.world_mcp_url = env.get("WORLD_MCP_URL", "")
        self.app_token = env.get("APP_TOKEN", "")
        self.state_dir = env.get("APP_STATE_DIR", "/tmp/halden-returns")
        self.policy_version = env.get("POLICY_VERSION", "1")
        self.bind = env.get("BIND", "127.0.0.1")
        self.port = int(env.get("PORT", "8080"))


def load(environ=None):
    return Config(environ)
