"""Small Docker Compose helpers shared by benchmark scripts."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def compose(*args: str, check: bool = True, capture: bool = True, timeout: int | None = None):
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        text=True,
        check=check,
        capture_output=capture,
        timeout=timeout,
    )


def service_name(engine: str, profile: str) -> str:
    engine_name = "mongodb" if engine == "mongodb" else "postgresql"
    return f"{engine_name}-{profile}"


def container_id(service: str) -> str:
    result = compose("ps", "-q", service)
    value = result.stdout.strip()
    if not value:
        raise RuntimeError(f"No container id found for Compose service {service}")
    return value.splitlines()[0]


def inspect_container(container: str) -> dict:
    result = subprocess.run(
        ["docker", "inspect", container], text=True, capture_output=True, check=True
    )
    return json.loads(result.stdout)[0]
