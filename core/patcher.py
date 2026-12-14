"""antigravity detector, theme css deployer, and safe asar loader patcher."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from typing import Any

from core import asar_tool
from core.css_generator import generate_theme_css
from core.presets import DEFAULT_CONFIG, merge_config

BOOT_MODULE_REL = "dist/_agy_theme_boot.js"
BACKUP_NAME = "app.asar.agy-theme-backup"
DEPLOY_DIR_NAME = "agy-theme-studio"
LOCAL_LOADER_PATH = pathlib.Path(__file__).resolve().parent / "theme_loader.js"


def default_app_dir() -> pathlib.Path:
    """return default windows antigravity install directory."""
    local = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
    return pathlib.Path(local) / "Programs" / "Antigravity"


def resolve_paths(app_dir: pathlib.Path | None = None) -> dict[str, pathlib.Path]:
    root = app_dir if app_dir is not None else default_app_dir()
    resources = root / "resources"
    return {
        "app_dir": root,
        "resources": resources,
        "asar": resources / "app.asar",
        "backup": resources / BACKUP_NAME,
        "deploy_dir": resources / DEPLOY_DIR_NAME,
        "deploy_css": resources / DEPLOY_DIR_NAME / "theme.css",
    }


def is_antigravity_running() -> bool:
    """check if antigravity.exe is currently running on windows."""
    if os.name != "nt":
        return False
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq Antigravity.exe", "/NH"],
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "antigravity.exe" in out.lower()
    except Exception:
        return False


def stop_antigravity_processes() -> None:
    """terminate running antigravity processes on windows."""
    if os.name != "nt":
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for image in ("Antigravity.exe", "language_server.exe"):
        subprocess.run(
            ["taskkill", "/F", "/IM", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
        )
    time.sleep(2.0)


def get_status(app_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """inspect antigravity installation and theme loader patch state."""
    p = resolve_paths(app_dir)
    asar_exists = p["asar"].is_file()
    patched = False
    loader_up_to_date = False
    app_version = ""
    if asar_exists:
        try:
            pkg = json.loads(asar_tool.read_asar_file(p["asar"], "package.json").decode("utf-8"))
            app_version = str(pkg.get("version") or "")
            patched = pkg.get("main") == BOOT_MODULE_REL
            if patched and LOCAL_LOADER_PATH.is_file():
                packed_loader = asar_tool.read_asar_file(p["asar"], BOOT_MODULE_REL)
                local_sha = hashlib.sha256(LOCAL_LOADER_PATH.read_bytes()).hexdigest()
                packed_sha = hashlib.sha256(packed_loader).hexdigest()
                loader_up_to_date = local_sha == packed_sha
        except Exception:
            patched = False
            loader_up_to_date = False

    loader_status_file = p["deploy_dir"] / "loader-status.json"
    loader_active = False
    loader_targets = 0
    last_inject_at = ""
    if loader_status_file.is_file():
        try:
            lstat = json.loads(loader_status_file.read_text(encoding="utf-8"))
            loader_targets = int(lstat.get("activeTargets") or 0)
            loader_active = loader_targets > 0
            last_inject_at = str(lstat.get("lastInjectAt") or "")
        except Exception:
            pass

    deployed_css = p["deploy_css"]
    return {
        "app_dir": str(p["app_dir"]),
        "resources_dir": str(p["resources"]),
        "app_found": p["resources"].is_dir(),
        "asar_exists": asar_exists,
        "app_version": app_version,
        "patched": patched,
        "loader_up_to_date": loader_up_to_date,
        "loader_active": loader_active,
        "loader_targets": loader_targets,
        "last_inject_at": last_inject_at,
        "backup_exists": p["backup"].is_file(),
        "running": is_antigravity_running() if app_dir is None else False,
        "deployed_css_exists": deployed_css.is_file(),
        "deployed_css_bytes": deployed_css.stat().st_size if deployed_css.is_file() else 0,
    }


def deploy_css(
    css_text: str,
    project_root: pathlib.Path,
    app_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """write theme.css to local dist/ and atomically deploy to antigravity resources."""
    local_dist = project_root / "dist"
    local_dist.mkdir(parents=True, exist_ok=True)
    local_css = local_dist / "theme.css"
    local_css.write_text(css_text, encoding="utf-8")

    p = resolve_paths(app_dir)
    deployed = False
    deployed_path = ""
    if p["resources"].is_dir():
        p["deploy_dir"].mkdir(parents=True, exist_ok=True)
        tmp_css = p["deploy_css"].with_name("theme.css.tmp")
        tmp_css.write_text(css_text, encoding="utf-8")
        os.replace(tmp_css, p["deploy_css"])
        deployed = True
        deployed_path = str(p["deploy_css"])

    return {
        "local_path": str(local_css),
        "deployed": deployed,
        "deployed_path": deployed_path,
        "css_bytes": len(css_text.encode("utf-8")),
    }


def install_loader(
    project_root: pathlib.Path,
    app_dir: pathlib.Path | None = None,
    kill_running: bool = False,
) -> dict[str, Any]:
    """backup app.asar, inject theme_loader.js boot wrapper, and deploy theme.css."""
    p = resolve_paths(app_dir)
    if not p["asar"].is_file():
        raise FileNotFoundError(f"khong tim thay app.asar tai: {p['asar']}")

    if app_dir is None and is_antigravity_running():
        if not kill_running:
            raise RuntimeError(
                "Antigravity dang chay. Hay dong Antigravity truoc hoac chay voi co --kill-running."
            )
        stop_antigravity_processes()

    loader_src = project_root / "core" / "theme_loader.js"
    if not loader_src.is_file():
        raise FileNotFoundError(f"khong tim thay loader script: {loader_src}")
    loader_bytes = loader_src.read_bytes()

    # read original package.json from pristine backup when re-patching, else from current asar
    source_for_pkg = p["backup"] if p["backup"].is_file() else p["asar"]
    pkg = json.loads(asar_tool.read_asar_file(source_for_pkg, "package.json").decode("utf-8"))
    pkg["main"] = BOOT_MODULE_REL
    new_pkg_bytes = (json.dumps(pkg, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    if not p["backup"].is_file():
        shutil.copy2(p["asar"], p["backup"])

    staged_asar = p["asar"].with_name("app.asar.agy-theme-new")
    try:
        stats = asar_tool.patch_asar(
            p["backup"],
            {
                "package.json": new_pkg_bytes,
                BOOT_MODULE_REL: loader_bytes,
            },
            staged_asar,
        )
        asar_tool.verify_asar(staged_asar, check_paths=["package.json", BOOT_MODULE_REL, "dist/main.js"])
        os.replace(staged_asar, p["asar"])
    finally:
        if staged_asar.exists():
            staged_asar.unlink(missing_ok=True)

    cfg_path = project_root / "theme.config.json"
    if cfg_path.is_file():
        try:
            cfg = merge_config(json.loads(cfg_path.read_text(encoding="utf-8")))
        except Exception:
            cfg = merge_config(DEFAULT_CONFIG)
    else:
        cfg = merge_config(DEFAULT_CONFIG)

    css_text = generate_theme_css(cfg, project_root / "assets")
    deploy_res = deploy_css(css_text, project_root, app_dir=app_dir)

    return {
        "ok": True,
        "backup": str(p["backup"]),
        "asar_stats": stats,
        "deploy": deploy_res,
    }


def uninstall_loader(
    app_dir: pathlib.Path | None = None,
    kill_running: bool = False,
) -> dict[str, Any]:
    """restore pristine app.asar backup and clean deployed theme files."""
    p = resolve_paths(app_dir)
    if app_dir is None and is_antigravity_running():
        if not kill_running:
            raise RuntimeError(
                "Antigravity dang chay. Hay dong Antigravity truoc hoac chay voi co --kill-running."
            )
        stop_antigravity_processes()

    restored = False
    if p["backup"].is_file():
        tmp_restore = p["asar"].with_name("app.asar.agy-theme-restore")
        shutil.copy2(p["backup"], tmp_restore)
        os.replace(tmp_restore, p["asar"])
        p["backup"].unlink(missing_ok=True)
        restored = True

    removed_theme_dir = False
    if p["deploy_dir"].exists():
        shutil.rmtree(p["deploy_dir"], ignore_errors=True)
        removed_theme_dir = True

    return {
        "ok": True,
        "restored_asar": restored,
        "removed_theme_dir": removed_theme_dir,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity Theme Studio Loader CLI")
    parser.add_argument("action", choices=["status", "install", "uninstall"])
    parser.add_argument("--kill-running", action="store_true", help="close running Antigravity first")
    parser.add_argument("--app-dir", type=pathlib.Path, default=None, help="override Antigravity install root")
    args = parser.parse_args(argv)

    project_root = pathlib.Path(__file__).resolve().parent.parent
    try:
        if args.action == "status":
            res = get_status(args.app_dir)
        elif args.action == "install":
            res = install_loader(project_root, app_dir=args.app_dir, kill_running=args.kill_running)
        else:
            res = uninstall_loader(app_dir=args.app_dir, kill_running=args.kill_running)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"[agy-theme] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
