import os
from pathlib import Path

import yaml
from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parents[1]

load_dotenv(ROOT_DIR / ".env")


def load_config(name=None):
    name = name or os.getenv("AGENT_CONFIG", "baseline")

    if name not in ("baseline", "candidate"):
        raise ValueError(f"Unknown config: {name}")

    with open(
        ROOT_DIR / "configs/common.yaml",
        encoding="utf-8",
    ) as f:
        config = yaml.safe_load(f)

    with open(
        ROOT_DIR / f"configs/{name}.yaml",
        encoding="utf-8",
    ) as f:
        overrides = yaml.safe_load(f)

    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(
            config.get(key), dict
        ):
            config[key].update(value)
        else:
            config[key] = value

    return config


CONFIG = load_config()

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "nimbusdesk"),
    "user": os.getenv("DB_USER", "nimbus"),
    "password": os.environ["POSTGRES_PASSWORD"],
    "connect_timeout": 5,
}

LLM_BASE_URL = os.getenv(
    "LLM_BASE_URL",
    "http://localhost:8001/v1",
)

TOOLS_BASE_URL = os.getenv(
    "TOOLS_BASE_URL",
    "http://localhost:8002",
)