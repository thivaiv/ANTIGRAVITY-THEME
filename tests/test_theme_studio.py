"""automated unit and integration tests for antigravity theme studio."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import pathlib
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import asar_tool, patcher  # noqa: E402
from core.css_generator import generate_theme_css  # noqa: E402
from core.presets import DEFAULT_CONFIG, PRESETS  # noqa: E402
from server import create_server  # noqa: E402

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def _build_synthetic_asar(dst: pathlib.Path, files: dict[str, bytes]) -> None:
    """build a minimal valid electron asar archive for unit testing."""
    header: dict = {"files": {}}
    payloads: list[bytes] = []
    offset = 0
    for rel, data in files.items():
        parts = rel.split("/")
        node = header
        for part in parts[:-1]:
            node = node["files"].setdefault(part, {"files": {}})
        node["files"][parts[-1]] = {
            "size": len(data),
            "offset": str(offset),
            "integrity": asar_tool.compute_integrity(data),
        }
        if rel.endswith(".sh"):
            node["files"][parts[-1]]["executable"] = True
        payloads.append(data)
        offset += len(data)

    # include an unpacked directory entry to verify lossless preservation
    header["files"]["native.node"] = {"unpacked": True, "size": 123}

    json_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    pad = (4 - (len(json_bytes) % 4)) % 4
    header_size = 8 + len(json_bytes) + pad
    hdr = struct.pack("<IIII", 4, header_size, header_size - 4, len(json_bytes))
    with dst.open("wb") as f:
        f.write(hdr)
        f.write(json_bytes)
        if pad:
            f.write(b"\x00" * pad)
        for p in payloads:
            f.write(p)


class AsarToolTests(unittest.TestCase):
    def test_synthetic_patch_and_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            src = root / "app.asar"
            dst = root / "patched.asar"
            _build_synthetic_asar(
                src,
                {
                    "package.json": b'{"name":"demo","main":"dist/main.js"}\n',
                    "dist/main.js": b'console.log("ok");\n',
                    "bin/run.sh": b"#!/bin/sh\necho hi\n",
                },
            )
            stats = asar_tool.patch_asar(
                src,
                {
                    "package.json": b'{"name":"demo","main":"dist/_agy_theme_boot.js"}\n',
                    "dist/_agy_theme_boot.js": b'require("./main.js");\n',
                },
                dst,
            )
            self.assertEqual(stats["unpacked_files"], 1)
            ver = asar_tool.verify_asar(dst)
            self.assertEqual(ver["packed_files"], 4)
            self.assertEqual(ver["unpacked_files"], 1)
            self.assertEqual(asar_tool.read_asar_file(dst, "dist/main.js"), b'console.log("ok");\n')
            self.assertIn(b"_agy_theme_boot.js", asar_tool.read_asar_file(dst, "package.json"))

            hdr, _ = asar_tool.read_asar_header(dst)
            self.assertTrue(hdr["files"]["bin"]["files"]["run.sh"]["executable"])
            self.assertTrue(hdr["files"]["native.node"]["unpacked"])

    def test_real_asar_temp_copy_install_and_uninstall(self) -> None:
        real_asar = patcher.default_app_dir() / "resources" / "app.asar"
        if not real_asar.is_file():
            self.skipTest("local Antigravity app.asar not installed")

        orig_sha = hashlib.sha256(real_asar.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            fake_app = pathlib.Path(td) / "Antigravity"
            res_dir = fake_app / "resources"
            res_dir.mkdir(parents=True)
            temp_asar = res_dir / "app.asar"
            shutil.copy2(real_asar, temp_asar)

            orig_header, _ = asar_tool.read_asar_header(temp_asar)
            orig_ver = asar_tool.verify_asar(temp_asar, check_paths=["package.json", "dist/main.js"])

            inst = patcher.install_loader(ROOT, app_dir=fake_app, kill_running=False)
            self.assertTrue(inst["ok"])
            self.assertTrue(inst["deploy"]["deployed"])
            self.assertEqual(inst["asar_stats"]["unpacked_files"], orig_ver["unpacked_files"])

            st = patcher.get_status(app_dir=fake_app)
            self.assertTrue(st["patched"])
            self.assertTrue(st["loader_up_to_date"])
            self.assertTrue(st["backup_exists"])
            self.assertTrue(st["deployed_css_exists"])

            patched_ver = asar_tool.verify_asar(
                temp_asar,
                check_paths=["package.json", patcher.BOOT_MODULE_REL, "dist/main.js"],
            )
            already_had_boot = "_agy_theme_boot.js" in orig_header.get("files", {}).get("dist", {}).get("files", {})
            expected_packed = orig_ver["packed_files"] + (0 if already_had_boot else 1)
            self.assertEqual(patched_ver["unpacked_files"], orig_ver["unpacked_files"])
            self.assertEqual(patched_ver["packed_files"], expected_packed)

            patched_header, _ = asar_tool.read_asar_header(temp_asar)
            self.assertIn("dist", patched_header["files"])
            self.assertEqual(set(orig_header["files"].keys()), set(patched_header["files"].keys()))

            uninst = patcher.uninstall_loader(app_dir=fake_app, kill_running=False)
            self.assertTrue(uninst["restored_asar"])
            self.assertTrue(uninst["removed_theme_dir"])
            restored_sha = hashlib.sha256(temp_asar.read_bytes()).hexdigest()
            self.assertEqual(restored_sha, orig_sha)


class CssGeneratorTests(unittest.TestCase):
    def test_all_presets_valid_braces(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            assets = pathlib.Path(td)
            for pid in PRESETS:
                cfg = copy.deepcopy(DEFAULT_CONFIG)
                cfg["preset"] = pid
                css = generate_theme_css(cfg, assets)
                self.assertIn("antigravity theme studio", css.lower())
                self.assertIn('[data-testid="agent-response"]', css)
                self.assertIn(".agy-sheet[data-sheet-inset] [data-testid=\"aux-pane-split\"] > div:first-child > div.browser-hole-opaque", css)
                self.assertIn("body:not(.theme-light) .leading-relaxed", css)
                self.assertIn("backdrop-filter: blur(10px)", css)
                self.assertIn(".leading-relaxed .leading-relaxed", css)
                self.assertIn("--background: transparent !important;", css)
                self.assertIn('[data-main-content-body] [class*="bg-gradient-to-t"]', css)
                self.assertIn(':not([role="navigation"] [data-testid="conversation-list-sidebar"])', css)
                self.assertIn(".surface-composer > .surface-composer-card", css)
                self.assertIn("#agy-theme-hud", css)
                self.assertEqual(css.count(":has("), 0)
                self.assertLessEqual(css.count("backdrop-filter: blur"), 12)

    def test_wallpaper_and_avatars_direct_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            assets = pathlib.Path(td)
            (assets / "bg.png").write_bytes(TINY_PNG)
            (assets / "me.png").write_bytes(TINY_PNG)
            (assets / "bot.png").write_bytes(TINY_PNG)

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["wallpaper"].update({"enabled": True, "image": "bg.png", "blur": 8})
            cfg["userAvatar"].update({"enabled": True, "image": "me.png", "size": 42, "radius": 50})
            cfg["agentAvatar"].update({"enabled": True, "mode": "image", "image": "bot.png", "style": "clean"})

            css = generate_theme_css(cfg, assets)
            # ensure base64 data uri is inside html::before directly, not in a css custom variable
            self.assertIn("html::before {", css)
            self.assertIn("filter: blur(8px)", css)
            self.assertIn("body .agy-user-bubble-frame::before {", css)
            self.assertIn("width: 42px", css)
            self.assertIn("top: -48px !important;", css)
            self.assertIn("z-index: 2 !important;", css)
            self.assertIn("border-radius: 50%", css)
            self.assertIn("transform: none !important;", css)
            self.assertNotIn("--agy-ts-wallpaper", css)

    def test_disabled_wallpaper_and_avatars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            assets = pathlib.Path(td)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["wallpaper"]["enabled"] = False
            cfg["userAvatar"]["enabled"] = False
            cfg["agentAvatar"]["enabled"] = False
            css = generate_theme_css(cfg, assets)
            self.assertIn("content: none !important;", css)
            self.assertNotIn("body .agy-user-bubble-frame::before {", css)
            self.assertNotIn('[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"]::before {', css)

    def test_unbalanced_custom_css_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            assets = pathlib.Path(td)
            (assets / "bg.png").write_bytes(TINY_PNG)
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["wallpaper"].update({"enabled": True, "image": "bg.png"})
            cfg["customCss"] = "body { color: red;"
            with self.assertRaises(ValueError):
                generate_theme_css(cfg, assets)

    def test_character_presets_and_sukonbu_topper(self) -> None:
        self.assertIn("kazama-iroha", PRESETS)
        self.assertIn("shirakami-fubuki", PRESETS)

        iroha_cfg = copy.deepcopy(DEFAULT_CONFIG)
        iroha_cfg["preset"] = "kazama-iroha"
        iroha_css = generate_theme_css(iroha_cfg, ROOT / "assets")
        self.assertIn("#E8C684", iroha_css)
        self.assertIn("#72B3A6", iroha_css)
        self.assertEqual(iroha_css.count(":has("), 0)
        self.assertLessEqual(iroha_css.count("backdrop-filter: blur"), 12)

        fbk_cfg = copy.deepcopy(DEFAULT_CONFIG)
        fbk_cfg["preset"] = "shirakami-fubuki"
        fbk_cfg["agentAvatar"].update({
            "enabled": True,
            "mode": "image",
            "image": "agent_avatar_sukonbu_minimal.png",
            "size": 62,
            "offset": 0,
            "style": "topper",
        })
        fbk_css = generate_theme_css(fbk_cfg, ROOT / "assets")
        self.assertIn("#63E2FF", fbk_css)
        self.assertIn("#FFD452", fbk_css)
        self.assertIn("width: 81px !important;", fbk_css)
        self.assertIn("height: 62px !important;", fbk_css)
        self.assertEqual(fbk_css.count(":has("), 0)
        self.assertLessEqual(fbk_css.count("backdrop-filter: blur"), 12)

    def test_agent_topper_style_wide_flush(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            assets = pathlib.Path(td)
            # build synthetic 200x100 png header for 2.0 aspect ratio check
            fake_wide_png = bytearray(TINY_PNG)
            fake_wide_png[16:24] = struct.pack(">II", 200, 100)
            (assets / "wide.png").write_bytes(bytes(fake_wide_png))

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["agentAvatar"].update({
                "enabled": True,
                "mode": "image",
                "image": "wide.png",
                "size": 52,
                "offset": 0,
                "style": "topper",
            })
            css = generate_theme_css(cfg, assets)
            self.assertIn("width: 104px !important;", css)
            self.assertIn("height: 52px !important;", css)
            self.assertIn("top: -51px !important;", css)
            self.assertIn("left: 10px !important;", css)
            self.assertIn("border-top-left-radius: 6px !important;", css)
            self.assertEqual(css.count(":has("), 0)
            self.assertLessEqual(css.count("backdrop-filter: blur"), 12)


class JsLoaderSyntaxTests(unittest.TestCase):
    def test_theme_loader_balanced_and_safe(self) -> None:
        js = (ROOT / "core" / "theme_loader.js").read_text(encoding="utf-8")
        self.assertIn('require("./main.js")', js)
        self.assertIn("web-contents-created", js)
        self.assertIn("defaultSession", js)
        self.assertIn("loader-status.json", js)
        self.assertIn("setTitleBarOverlay", js)
        self.assertIn("#00000000", js)
        self.assertIn("height: 44", js)
        self.assertIn("loaderVersion: 6", js)
        self.assertIn("fs.promises", js)
        self.assertIn("appliedStamp", js)
        self.assertIn("insertCSS(css)", js)
        self.assertNotIn('cssOrigin: "user"', js)
        # verify basic delimiter parity after stripping quoted string literals
        import re
        stripped = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', js)
        self.assertEqual(stripped.count("{"), stripped.count("}"))
        self.assertEqual(stripped.count("("), stripped.count(")"))


class ServerSmokeTests(unittest.TestCase):
    def test_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "studio"
            (proj / "web").mkdir(parents=True)
            shutil.copy2(ROOT / "web" / "index.html", proj / "web" / "index.html")
            fake_app = pathlib.Path(td) / "Antigravity"
            (fake_app / "resources").mkdir(parents=True)

            srv, _app = create_server(proj, port=0, app_dir=fake_app)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(base + "/") as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Antigravity Theme Studio", resp.read())

                with urllib.request.urlopen(base + "/api/state") as resp:
                    st = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("config", st)
                    self.assertEqual(len(st["presets"]), len(PRESETS))
                    self.assertIn("avatarCatalog", st)
                    self.assertIn("characterBundles", st)
                    self.assertIn("assetAspects", st)
                    self.assertGreaterEqual(len(st["characterBundles"]), 2)
                    bundles_by_id = {b["id"]: b for b in st["characterBundles"]}
                    self.assertEqual(bundles_by_id["iroha-combo"]["wallpaper"], "wallpaper_z7364961905209_e253020f7d27119789f1926b7.jpg")
                    self.assertEqual(bundles_by_id["fubuki-combo"]["wallpaper"], "wallpaper_G94ys18akAAm-Jg.webp")

                data_url = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode("ascii")
                req = urllib.request.Request(
                    base + "/api/upload",
                    data=json.dumps({"kind": "wallpaper", "filename": "wall.png", "dataUrl": data_url}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    up = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(up["ok"])
                    self.assertTrue((fake_app / "resources" / "agy-theme-studio" / "theme.css").is_file())
                    saved_wp = up["config"]["wallpaper"]["image"]

                # mutate blur and darkOverlay, then verify reset-params restores defaults while preserving wallpaper
                mod_cfg = copy.deepcopy(up["config"])
                mod_cfg["wallpaper"]["blur"] = 18
                mod_cfg["surfaces"]["panelBlur"] = 22
                req_cfg = urllib.request.Request(
                    base + "/api/config",
                    data=json.dumps(mod_cfg).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req_cfg).close()

                req_rp = urllib.request.Request(
                    base + "/api/reset-params",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_rp) as resp:
                    rp = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(rp["ok"])
                    self.assertEqual(rp["config"]["wallpaper"]["image"], saved_wp)
                    self.assertEqual(rp["config"]["wallpaper"]["blur"], DEFAULT_CONFIG["wallpaper"]["blur"])
                    self.assertEqual(rp["config"]["surfaces"]["panelBlur"], DEFAULT_CONFIG["surfaces"]["panelBlur"])

                with urllib.request.urlopen(base + "/api/export") as resp:
                    bundle = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(bundle["format"], "antigravity-theme-studio/v1")
                    self.assertTrue(len(bundle["assets"]) >= 1)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
