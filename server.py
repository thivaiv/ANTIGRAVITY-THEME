"""local web studio server for antigravity theme studio (python stdlib only)."""

from __future__ import annotations

import argparse
import base64
import copy
import importlib
import json
import mimetypes
import pathlib
import re
import sys
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import core.css_generator as css_gen_mod
import core.presets as presets_mod
from core.css_generator import MIME_BY_EXT, file_to_data_uri
from core.patcher import deploy_css, get_status

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 mb cap per image
DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
}


class ThemeStudioApp:
    """stateful controller managing config, assets, css generation, and deployment."""

    def __init__(self, project_root: pathlib.Path, app_dir: pathlib.Path | None = None) -> None:
        self.project_root = project_root
        self.app_dir = app_dir
        self.config_path = project_root / "theme.config.json"
        self.assets_dir = project_root / "assets"
        self.web_index = project_root / "web" / "index.html"
        self.lock = threading.Lock()
        self._mod_stamps: dict[str, int] = {}
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        if not self.config_path.is_file():
            self.save_config(copy.deepcopy(presets_mod.DEFAULT_CONFIG))

    def _ensure_fresh_modules(self) -> None:
        """reload presets/css_generator when edited on disk while server is running."""
        for name, mod in (("presets", presets_mod), ("css_generator", css_gen_mod)):
            p = pathlib.Path(mod.__file__ or "")
            if not p.is_file():
                continue
            mtime = p.stat().st_mtime_ns
            prev = self._mod_stamps.get(name)
            if prev is None:
                self._mod_stamps[name] = mtime
            elif mtime != prev:
                importlib.reload(mod)
                self._mod_stamps[name] = mtime

    def load_config(self) -> dict[str, Any]:
        self._ensure_fresh_modules()
        if not self.config_path.is_file():
            return copy.deepcopy(presets_mod.DEFAULT_CONFIG)
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        return presets_mod.merge_config(raw)

    def save_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self._ensure_fresh_modules()
        clean = presets_mod.merge_config(cfg)
        self.config_path.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return clean

    def list_assets(self) -> list[str]:
        if not self.assets_dir.is_dir():
            return []
        return sorted(
            p.name
            for p in self.assets_dir.iterdir()
            if p.is_file() and p.suffix.lower() in MIME_BY_EXT
        )

    def build_and_deploy(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self._ensure_fresh_modules()
        css = css_gen_mod.generate_theme_css(cfg, self.assets_dir)
        return deploy_css(css, self.project_root, app_dir=self.app_dir)

    def get_avatar_catalog(self) -> list[dict[str, Any]]:
        """build built-in mascot catalog filtered to assets present on disk."""
        catalog: list[dict[str, Any]] = []
        for item in presets_mod.AGENT_AVATAR_GALLERY:
            entry = copy.deepcopy(item)
            img = str(entry.get("image") or "")
            if entry.get("mode") == "image":
                img_path = self.assets_dir / img
                if not img or not img_path.is_file():
                    continue
                entry["aspectRatio"] = round(
                    css_gen_mod._read_image_aspect_ratio(img, self.assets_dir, default=1.0), 4
                )
            else:
                entry["aspectRatio"] = 1.0
            catalog.append(entry)
        return catalog

    def get_asset_aspects(self, assets: list[str]) -> dict[str, float]:
        """compute width/height aspect ratios for saved image assets."""
        aspects: dict[str, float] = {}
        for name in assets:
            aspects[name] = round(
                css_gen_mod._read_image_aspect_ratio(name, self.assets_dir, default=1.0), 4
            )
        return aspects

    def get_state(self) -> dict[str, Any]:
        with self.lock:
            cfg = self.load_config()
            assets = self.list_assets()
            return {
                "config": cfg,
                "presets": list(presets_mod.PRESETS.values()),
                "avatarCatalog": self.get_avatar_catalog(),
                "characterBundles": copy.deepcopy(presets_mod.CHARACTER_BUNDLES),
                "assetAspects": self.get_asset_aspects(assets),
                "status": get_status(self.app_dir),
                "assets": assets,
            }

    def update_config(self, incoming: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            cfg = self.save_config(incoming)
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "config": cfg,
                "deploy": deploy_info,
                "status": get_status(self.app_dir),
            }

    def save_upload(self, kind: str, filename: str, data_url: str) -> dict[str, Any]:
        if kind not in ("wallpaper", "user_avatar", "agent_avatar"):
            raise ValueError("loai anh khong hop le")
        m = DATA_URL_RE.match(str(data_url or "").strip())
        if not m:
            raise ValueError("du lieu anh phai la data url base64 hop le")
        mime = m.group(1).lower()
        b64_payload = m.group(2)
        try:
            raw_bytes = base64.b64decode(b64_payload, validate=True)
        except Exception as exc:
            raise ValueError("khong giai ma duoc base64 anh") from exc
        if not raw_bytes or len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError("kich thuoc anh vuot qua gioi han 15 mb hoac rong")

        ext = pathlib.Path(filename or "").suffix.lower()
        if ext not in MIME_BY_EXT:
            ext = MIME_TO_EXT.get(mime, ".png")
        stem = SAFE_NAME_RE.sub("_", pathlib.Path(filename or "image").stem).strip("._") or "image"
        dest_name = f"{kind}_{stem[:40]}{ext}"
        dest_path = self.assets_dir / dest_name
        dest_path.write_bytes(raw_bytes)

        with self.lock:
            cfg = self.load_config()
            if kind == "wallpaper":
                cfg["wallpaper"]["image"] = dest_name
                cfg["wallpaper"]["enabled"] = True
            elif kind == "user_avatar":
                cfg["userAvatar"]["image"] = dest_name
                cfg["userAvatar"]["enabled"] = True
            elif kind == "agent_avatar":
                cfg["agentAvatar"]["image"] = dest_name
                cfg["agentAvatar"]["mode"] = "image"
                cfg["agentAvatar"]["enabled"] = True
            cfg = self.save_config(cfg)
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "filename": dest_name,
                "config": cfg,
                "deploy": deploy_info,
                "assets": self.list_assets(),
                "status": get_status(self.app_dir),
            }

    def clear_image(self, kind: str) -> dict[str, Any]:
        if kind not in ("wallpaper", "user_avatar", "agent_avatar"):
            raise ValueError("loai anh khong hop le")
        with self.lock:
            cfg = self.load_config()
            if kind == "wallpaper":
                cfg["wallpaper"]["image"] = ""
                cfg["wallpaper"]["enabled"] = False
            elif kind == "user_avatar":
                cfg["userAvatar"]["image"] = ""
            elif kind == "agent_avatar":
                cfg["agentAvatar"]["image"] = ""
                cfg["agentAvatar"]["mode"] = "svg_star"
            cfg = self.save_config(cfg)
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "config": cfg,
                "deploy": deploy_info,
                "status": get_status(self.app_dir),
            }

    def reset_params(self) -> dict[str, Any]:
        """reset sliders and custom colors to defaults while keeping uploaded images and mascot layout."""
        with self.lock:
            cur = self.load_config()
            fresh = copy.deepcopy(presets_mod.DEFAULT_CONFIG)
            wp_img = cur["wallpaper"].get("image", "")
            if wp_img:
                fresh["wallpaper"]["image"] = wp_img
                fresh["wallpaper"]["enabled"] = True
            u_img = cur["userAvatar"].get("image", "")
            if u_img:
                fresh["userAvatar"]["image"] = u_img
            fresh["userAvatar"]["enabled"] = bool(cur["userAvatar"].get("enabled", False)) and bool(u_img)
            a_img = cur["agentAvatar"].get("image", "")
            if a_img:
                fresh["agentAvatar"]["image"] = a_img
                fresh["agentAvatar"]["mode"] = cur["agentAvatar"].get("mode", "svg_star")
            if cur["agentAvatar"].get("style") == "topper":
                for k in ("style", "size", "offset", "radius", "borderWidth", "shadow"):
                    fresh["agentAvatar"][k] = cur["agentAvatar"].get(k, fresh["agentAvatar"][k])
            cfg = self.save_config(fresh)
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "config": cfg,
                "deploy": deploy_info,
                "status": get_status(self.app_dir),
            }

    def reset_defaults(self) -> dict[str, Any]:
        with self.lock:
            cfg = self.save_config(copy.deepcopy(presets_mod.DEFAULT_CONFIG))
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "config": cfg,
                "deploy": deploy_info,
                "status": get_status(self.app_dir),
            }

    def export_bundle(self) -> dict[str, Any]:
        with self.lock:
            cfg = self.load_config()
            embedded: dict[str, str] = {}
            for ref in (
                cfg["wallpaper"].get("image", ""),
                cfg["userAvatar"].get("image", ""),
                cfg["agentAvatar"].get("image", ""),
            ):
                if not ref or ref.startswith("data:"):
                    continue
                name = pathlib.Path(ref).name
                candidate = self.assets_dir / name
                if candidate.is_file():
                    embedded[name] = file_to_data_uri(candidate)
            return {
                "format": "antigravity-theme-studio/v1",
                "config": cfg,
                "assets": embedded,
            }

    def import_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or not isinstance(bundle.get("config"), dict):
            raise ValueError("file theme json khong hop le")
        assets_map = bundle.get("assets")
        if isinstance(assets_map, dict):
            for name, data_uri in assets_map.items():
                if not isinstance(data_uri, str):
                    continue
                m = DATA_URL_RE.match(data_uri.strip())
                if not m:
                    continue
                raw_bytes = base64.b64decode(m.group(2))
                if len(raw_bytes) > MAX_UPLOAD_BYTES:
                    continue
                clean_name = SAFE_NAME_RE.sub("_", pathlib.Path(str(name)).name)
                if clean_name:
                    (self.assets_dir / clean_name).write_bytes(raw_bytes)

        with self.lock:
            cfg = self.save_config(bundle["config"])
            deploy_info = self.build_and_deploy(cfg)
            return {
                "ok": True,
                "config": cfg,
                "deploy": deploy_info,
                "assets": self.list_assets(),
                "status": get_status(self.app_dir),
            }


def make_handler(app: ThemeStudioApp) -> type[BaseHTTPRequestHandler]:
    """create request handler bound to a themestudioapp instance."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # keep console output clean
            return

        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 25 * 1024 * 1024:
                raise ValueError("kich thuoc request khong hop le")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("payload phai la json object")
            return data

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "/index.html":
                if not app.web_index.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "web/index.html not found")
                    return
                body = app.web_index.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if path.startswith("/assets/"):
                rel = urllib.parse.unquote(path[len("/assets/"):])
                if "/" in rel or "\\" in rel or rel in ("", ".", "..", ".gitkeep"):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                target = app.assets_dir / rel
                if not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                mime = MIME_BY_EXT.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/state":
                self._send_json(HTTPStatus.OK, app.get_state())
                return

            if path == "/api/export":
                self._send_json(HTTPStatus.OK, app.export_bundle())
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/config":
                    data = self._read_json()
                    res = app.update_config(data)
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/upload":
                    data = self._read_json()
                    res = app.save_upload(
                        str(data.get("kind") or ""),
                        str(data.get("filename") or "image.png"),
                        str(data.get("dataUrl") or ""),
                    )
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/clear-image":
                    data = self._read_json()
                    res = app.clear_image(str(data.get("kind") or ""))
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/reset-params":
                    res = app.reset_params()
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/reset":
                    res = app.reset_defaults()
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/import":
                    data = self._read_json()
                    res = app.import_bundle(data)
                    self._send_json(HTTPStatus.OK, res)
                    return
                self.send_error(HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    return Handler


def create_server(
    project_root: pathlib.Path,
    port: int = 18420,
    app_dir: pathlib.Path | None = None,
) -> tuple[ThreadingHTTPServer, ThemeStudioApp]:
    """bind local http server on 127.0.0.1."""
    app = ThemeStudioApp(project_root, app_dir=app_dir)
    handler = make_handler(app)
    if port == 0:
        return ThreadingHTTPServer(("127.0.0.1", 0), handler), app
    for offset in range(20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port + offset), handler)
            return srv, app
        except OSError:
            continue
    return ThreadingHTTPServer(("127.0.0.1", 0), handler), app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity Theme Studio Web Server")
    parser.add_argument("--port", type=int, default=18420)
    parser.add_argument("--no-open", action="store_true", help="do not launch browser automatically")
    args = parser.parse_args(argv)

    project_root = pathlib.Path(__file__).resolve().parent
    srv, app = create_server(project_root, port=args.port)
    actual_port = srv.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    # build initial css on launch so theme.css stays in sync
    try:
        app.build_and_deploy(app.load_config())
    except Exception as exc:
        print(f"[agy-theme] warning on initial css build: {exc}", file=sys.stderr)

    print(f"Antigravity Theme Studio dang chay tai: {url}")
    print("Nhan Ctrl+C de tat server.")
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nDa tat Antigravity Theme Studio.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
