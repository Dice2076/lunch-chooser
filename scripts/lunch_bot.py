#!/usr/bin/env python3
"""Simple lunch vote web server with Google Maps Places search."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / "config" / "lunch.yaml"
VOTES_PATH = REPO_ROOT / "data" / "votes.json"
WEB_ROOT = REPO_ROOT / "web"


@dataclass
class GoogleMapsConfig:
    api_key_env: str
    default_location: str
    search_radius_meters: int


@dataclass
class LunchConfig:
    platform: str
    trigger: str
    google_maps: GoogleMapsConfig


def _parse_simple_yaml(path: Path) -> Dict[str, Any]:
    """Parse a minimal YAML subset (strings + one-level nesting)."""
    data: Dict[str, Any] = {}
    current_key = None
    current_indent = 0
    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()
            if stripped.startswith("- "):
                if current_key is None:
                    raise ValueError("List item without a key")
                item = stripped[2:].strip().strip('"')
                data.setdefault(current_key, []).append(item)
                continue
            if ":" in stripped:
                key, value = stripped.split(":", 1)
                key = key.strip()
                value = value.strip().strip('"')
                if value == "":
                    data[key] = {}
                    current_key = key
                    current_indent = indent
                else:
                    if indent > 0 and current_key is not None and indent > current_indent:
                        parent = data.setdefault(current_key, {})
                        if not isinstance(parent, dict):
                            raise ValueError(f"Invalid nesting for {key}")
                        parent[key] = value
                    else:
                        data[key] = value
                        current_key = key
                        current_indent = indent
                continue
            raise ValueError(f"Unsupported line: {line}")
    return data


def load_config() -> LunchConfig:
    raw = _parse_simple_yaml(CONFIG_PATH)
    google_raw = raw.get("google_maps", {})
    return LunchConfig(
        platform=raw.get("platform", "web"),
        trigger=raw.get("trigger", "http_server"),
        google_maps=GoogleMapsConfig(
            api_key_env=google_raw.get("api_key_env", "GOOGLE_MAPS_API_KEY"),
            default_location=google_raw.get("default_location", "Taipei"),
            search_radius_meters=int(google_raw.get("search_radius_meters", "1500")),
        ),
    )


def _load_votes() -> Dict[str, Any]:
    if not VOTES_PATH.exists():
        return {"votes": []}
    with VOTES_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_votes(payload: Dict[str, Any]) -> None:
    VOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with VOTES_PATH.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def _read_body(handler: BaseHTTPRequestHandler) -> Dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length == 0:
        return {}
    payload = handler.rfile.read(length).decode("utf-8")
    return json.loads(payload)


def _write_json(handler: BaseHTTPRequestHandler, status: int, payload: Dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _render_index(config: LunchConfig) -> bytes:
    template = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
    api_key = os.environ.get(config.google_maps.api_key_env, "")
    return template.replace("__GOOGLE_MAPS_API_KEY__", api_key).encode("utf-8")


class LunchHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/":
            config = load_config()
            body = _render_index(config)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/config":
            config = load_config()
            _write_json(
                self,
                HTTPStatus.OK,
                {
                    "default_location": config.google_maps.default_location,
                    "search_radius_meters": config.google_maps.search_radius_meters,
                },
            )
            return
        if parsed.path == "/votes":
            _write_json(self, HTTPStatus.OK, _load_votes())
            return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/vote":
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        data = _read_body(self)
        name = str(data.get("name", "")).strip()
        place_id = str(data.get("place_id", "")).strip()
        place_name = str(data.get("place_name", "")).strip()
        if not name or not place_id or not place_name:
            _write_json(self, HTTPStatus.BAD_REQUEST, {"error": "缺少必要欄位"})
            return
        votes = _load_votes()
        votes.setdefault("votes", []).append(
            {
                "name": name,
                "place_id": place_id,
                "place_name": place_name,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        _save_votes(votes)
        _write_json(self, HTTPStatus.OK, {"status": "ok"})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return


def serve(port: int = 8000) -> None:
    server = HTTPServer(("0.0.0.0", port), LunchHandler)
    print(f"Lunch vote server running on http://0.0.0.0:{port}")
    server.serve_forever()


def main(argv: list[str]) -> int:
    if not argv:
        print("Usage: lunch_bot.py serve [port]")
        return 1
    if argv[0] == "serve":
        port = int(argv[1]) if len(argv) > 1 else 8000
        serve(port)
        return 0
    print(f"Unknown command: {argv[0]}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
