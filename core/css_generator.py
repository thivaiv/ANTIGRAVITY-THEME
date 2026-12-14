"""generate theme.css from preset, wallpaper, surface, and chat avatar settings."""

from __future__ import annotations

import base64
import mimetypes
import pathlib
import re
import struct
import urllib.parse
from typing import Any

from core.presets import PRESETS, merge_config

MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
}

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def hex_to_rgb(hex_str: str, fallback: str = "17, 22, 31") -> str:
    """convert #rrggbb or #rgb hex color into 'r, g, b' string."""
    m = HEX_RE.match(str(hex_str or "").strip())
    if not m:
        return fallback
    raw = m.group(1)
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    r = int(raw[0:2], 16)
    g = int(raw[2:4], 16)
    b = int(raw[4:6], 16)
    return f"{r}, {g}, {b}"


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


_URI_CACHE: dict[tuple[str, int, int], str] = {}
_WP_PH = "__AGY_WP_URI__"
_USER_AV_PH = "__AGY_USER_AV_URI__"
_AGENT_AV_PH = "__AGY_AGENT_AV_URI__"


def file_to_data_uri(path: pathlib.Path) -> str:
    """encode an image file as a base64 data uri with mtime:size caching."""
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        cached = _URI_CACHE.get(key)
        if cached is not None:
            return cached
    except OSError:
        key = None
    ext = path.suffix.lower()
    mime = MIME_BY_EXT.get(ext) or mimetypes.guess_type(path.name)[0] or "image/png"
    raw = path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    uri = f"data:{mime};base64,{b64}"
    if key is not None:
        _URI_CACHE[key] = uri
        if len(_URI_CACHE) > 16:
            _URI_CACHE.pop(next(iter(_URI_CACHE)))
    return uri


def _read_image_aspect_ratio(image_ref: str, assets_dir: pathlib.Path, default: float = 1.83) -> float:
    """read png header dimensions to compute width/height aspect ratio for wide topper avatars."""
    ref = str(image_ref or "").strip()
    if not ref:
        return default
    raw = b""
    if ref.startswith("data:image/png;base64,"):
        payload = ref.split(",", 1)[1].strip()[:64]
        pad = (-len(payload)) % 4
        try:
            raw = base64.b64decode(payload + ("=" * pad))
        except Exception:
            return default
    else:
        candidate = assets_dir / pathlib.Path(ref).name
        target = candidate if candidate.is_file() else pathlib.Path(ref)
        if target.is_file():
            try:
                with target.open("rb") as f:
                    raw = f.read(32)
            except OSError:
                return default
    if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", raw[16:24])
        if h > 0:
            return _clamp(w / h, 1.0, 2.6, default)
    return default


def resolve_image_uri(image_ref: str, assets_dir: pathlib.Path) -> str:
    """resolve an image config reference (data uri, asset filename, or local path) to a data uri."""
    ref = str(image_ref or "").strip()
    if not ref:
        return ""
    if ref.startswith("data:image/"):
        return ref
    candidate = assets_dir / pathlib.Path(ref).name
    if candidate.is_file():
        return file_to_data_uri(candidate)
    direct = pathlib.Path(ref)
    if direct.is_file():
        return file_to_data_uri(direct)
    return ""


def build_star_svg_data_uri(bg_stops: list[str], icon_stops: list[str]) -> str:
    """build crisp vector 4-point gemini star data uri for ai avatar."""
    b0, b1, b2 = (bg_stops + ["#FAF7E6", "#F6ECC9", "#EBE3CC"])[:3]
    i0, i1, i2 = (icon_stops + ["#1F6E97", "#285C84", "#0E3252"])[:3]
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36" preserveAspectRatio="xMidYMid meet">'
        "<defs>"
        '<linearGradient id="kbg" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{b0}"/><stop offset="55%" stop-color="{b1}"/><stop offset="100%" stop-color="{b2}"/>'
        "</linearGradient>"
        '<linearGradient id="kgem" x1="15%" y1="15%" x2="85%" y2="85%">'
        f'<stop offset="0%" stop-color="{i0}"/><stop offset="52%" stop-color="{i1}"/><stop offset="100%" stop-color="{i2}"/>'
        "</linearGradient>"
        "</defs>"
        '<rect width="36" height="36" fill="url(#kbg)"/>'
        '<path d="M18 5.5 C18.35 13.6 22.4 17.65 30.5 18 C22.4 18.35 18.35 22.4 18 30.5 '
        'C17.65 22.4 13.6 18.35 5.5 18 C13.6 17.65 17.65 13.6 18 5.5 Z" fill="url(#kgem)"/>'
        "</svg>"
    )
    return "data:image/svg+xml," + urllib.parse.quote(svg, safe="")


def _check_balanced_braces(css: str) -> None:
    """validate balanced curly braces outside strings and comments."""
    depth = 0
    i = 0
    n = len(css)
    in_comment = False
    quote = ""
    while i < n:
        ch = css[i]
        nxt = css[i + 1] if i + 1 < n else ""
        if in_comment:
            if ch == "*" and nxt == "/":
                in_comment = False
                i += 2
                continue
        elif quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        else:
            if ch == "/" and nxt == "*":
                in_comment = True
                i += 2
                continue
            if ch in ('"', "'"):
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    raise ValueError("css khong hop le: du dau dong ngoac '}'")
        i += 1
    if depth != 0:
        raise ValueError(f"css khong hop le: thieu {depth} dau dong ngoac '}}'")


def _avatar_css_block(
    *,
    kind: str,
    cfg: dict[str, Any],
    image_uri: str,
    aspect_ratio: float = 1.0,
) -> str:
    if not cfg.get("enabled") or not image_uri:
        return ""

    style = str(cfg.get("style") or "peek").lower()
    if kind == "agent" and style == "topper":
        size = int(_clamp(cfg.get("size"), 24, 84, 52))
        width = int(round(size * _clamp(aspect_ratio, 1.0, 2.6, 1.83)))
        offset = int(_clamp(cfg.get("offset"), -16, 28, 0))
        top_offset = -(size - 1 + offset)
        margin_top = max(24, size + max(0, offset) + 6)
        return f"""
/* agent chat topper avatar sitting flush on top edge */
[data-testid="agent-response"],
[data-testid="agent-response"] [data-step-list],
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] {{
  overflow: visible !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] {{
  position: relative !important;
  isolation: isolate !important;
  margin-top: {margin_top}px !important;
  margin-left: 0 !important;
  padding: 0 0 4px 0 !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] > * {{
  position: relative !important;
  z-index: 1 !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] > :is([data-markdown-root], .leading-relaxed, [class*="prose"]) {{
  border-top-left-radius: 6px !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"]::before {{
  content: "" !important;
  position: absolute !important;
  top: {top_offset}px !important;
  left: 10px !important;
  width: {width}px !important;
  height: {size}px !important;
  z-index: 2 !important;
  opacity: 1 !important;
  border-radius: 0 !important;
  transform: none !important;
  background-image: url("{image_uri}") !important;
  background-size: 100% 100% !important;
  background-position: center bottom !important;
  background-repeat: no-repeat !important;
  border: none !important;
  box-shadow: none !important;
  filter: none !important;
  pointer-events: none !important;
}}
"""

    size = int(_clamp(cfg.get("size"), 20, 72, 36))
    offset = int(_clamp(cfg.get("offset"), -16, 28, 6))
    radius = int(_clamp(cfg.get("radius"), 0, 50, 24))
    border_w = int(_clamp(cfg.get("borderWidth"), 0, 6, 0))
    border_color = str(cfg.get("borderColor") or "#7AA89F").strip()
    if not HEX_RE.match(border_color):
        border_color = "#7AA89F"
    if not border_color.startswith("#"):
        border_color = "#" + border_color
    use_shadow = bool(cfg.get("shadow", True))

    top_offset = -(size + offset)
    margin_top = max(24, size + offset + 8)
    z_idx = 2 if offset >= 0 else 0
    is_svg = image_uri.startswith("data:image/svg+xml") or (kind == "agent" and str(cfg.get("mode") or "svg_star") != "image")
    bg_size_css = "100% 100%" if is_svg else "cover"
    img_render_css = ""

    if kind == "agent":
        transform_css = "transform: rotate(-8deg) !important;" if style == "peek" else "transform: none !important;"
        shadow_css = "box-shadow: 0 4px 12px rgba(0, 0, 0, 0.34) !important;" if use_shadow else "box-shadow: none !important;"
        border_css = f"border: {border_w}px solid {border_color} !important;" if border_w > 0 else "border: none !important;"
        return f"""
/* agent chat avatar */
[data-testid="agent-response"],
[data-testid="agent-response"] [data-step-list],
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] {{
  overflow: visible !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] {{
  position: relative !important;
  isolation: isolate !important;
  margin-top: {margin_top}px !important;
  margin-left: 0 !important;
  padding: 0 0 4px 0 !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] > * {{
  position: relative !important;
  z-index: 1 !important;
}}
[data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"]::before {{
  content: "" !important;
  position: absolute !important;
  top: {top_offset}px !important;
  left: 2px !important;
  width: {size}px !important;
  height: {size}px !important;
  z-index: {z_idx} !important;
  opacity: 1 !important;
  border-radius: {radius}% !important;
  {transform_css}
  background-image: url("{image_uri}") !important;
  background-size: {bg_size_css} !important;
  background-position: center !important;
  background-repeat: no-repeat !important;
{img_render_css}  {border_css}
  {shadow_css}
  filter: none !important;
  pointer-events: none !important;
}}
"""

    transform_css = "transform: rotate(8deg) !important;" if style == "peek" else "transform: none !important;"
    shadow_css = "box-shadow: 0 3px 10px rgba(0, 0, 0, 0.32) !important;" if use_shadow else "box-shadow: none !important;"
    border_css = f"border: {border_w}px solid {border_color} !important;" if border_w > 0 else "border: none !important;"
    return f"""
/* user chat avatar */
[class*="user-input-step"],
[class*="user-input-step"] > div,
body .agy-user-bubble-frame,
body [class*="group/user-input-step"] [class*="bg-card-border"],
body [data-testid="user-input-step"] [class*="bg-card-border"] {{
  overflow: visible !important;
}}
body .agy-user-bubble-frame {{
  margin-top: {margin_top}px !important;
  margin-right: 10px !important;
}}
body .agy-user-bubble-frame::before {{
  content: "" !important;
  position: absolute !important;
  top: {top_offset}px !important;
  left: auto !important;
  right: 2px !important;
  width: {size}px !important;
  height: {size}px !important;
  z-index: {z_idx} !important;
  opacity: 1 !important;
  border-radius: {radius}% !important;
  {transform_css}
  background-image: url("{image_uri}") !important;
  background-size: {bg_size_css} !important;
  background-position: center !important;
  background-repeat: no-repeat !important;
{img_render_css}  {border_css}
  {shadow_css}
  filter: none !important;
  pointer-events: none !important;
}}
"""


def generate_theme_css(raw_config: dict[str, Any], assets_dir: pathlib.Path) -> str:
    """build complete theme.css string from config and asset files."""
    cfg = merge_config(raw_config)
    preset = PRESETS[cfg["preset"]]
    dark = dict(preset["dark"])
    colors = cfg["colors"]
    for key in ("primary", "accent", "userBubbleStart", "userBubbleEnd", "surfaceBase", "sidebarBase"):
        val = str(colors.get(key) or "").strip()
        if val and HEX_RE.match(val):
            dark[key] = val if val.startswith("#") else f"#{val}"

    light = dict(preset["light"])
    wp = cfg["wallpaper"]
    surf = cfg["surfaces"]

    panel_alpha = _clamp(surf.get("panelOpacity"), 0.05, 0.96, 0.54)
    sidebar_alpha = _clamp(surf.get("sidebarOpacity"), 0.05, 0.96, 0.62)
    bubble_alpha = _clamp(surf.get("bubbleOpacity"), 0.05, 0.98, 0.66)
    agent_card_alpha = _clamp(surf.get("agentCardOpacity"), 0.10, 0.96, 0.62)
    panel_blur = int(_clamp(surf.get("panelBlur"), 0, 28, 10))
    panel_radius = int(_clamp(surf.get("panelRadius"), 0, 28, 14))
    glass_blur_css = (
        f"backdrop-filter: blur({panel_blur}px) !important; -webkit-backdrop-filter: blur({panel_blur}px) !important;"
        if panel_blur > 0
        else "backdrop-filter: none !important; -webkit-backdrop-filter: none !important;"
    )

    d_chrome_rgb = hex_to_rgb(dark["chromeBg"])
    d_surf_rgb = hex_to_rgb(dark["surfaceBase"])
    d_side_rgb = hex_to_rgb(dark["sidebarBase"])
    d_card_rgb = hex_to_rgb(dark["agentCardBg"])
    d_b1_rgb = hex_to_rgb(dark["userBubbleStart"])
    d_b2_rgb = hex_to_rgb(dark["userBubbleEnd"])
    d_border_rgb = hex_to_rgb(dark["borderTint"])
    d_primary_rgb = hex_to_rgb(dark["primary"])
    d_accent_rgb = hex_to_rgb(dark["accent"])

    l_chrome_rgb = hex_to_rgb(light["chromeBg"], "229, 221, 176")
    l_surf_rgb = hex_to_rgb(light["surfaceBase"], "247, 243, 214")
    l_side_rgb = hex_to_rgb(light["sidebarBase"], "235, 229, 194")
    l_bubble_rgb = hex_to_rgb(light["userBubbleBg"], "234, 227, 189")
    l_card_rgb = hex_to_rgb(light["agentCardBg"], "251, 247, 222")
    l_primary_rgb = hex_to_rgb(light["primary"], "67, 67, 108")

    # resolve wallpaper directly inside html::before (never via css variables so >2mb images work)
    wp_uri = resolve_image_uri(wp.get("image", ""), assets_dir) if wp.get("enabled") else ""
    wp_pos = str(wp.get("position") or "center center").strip()
    wp_size = str(wp.get("size") or "cover").strip()
    if wp_size not in ("cover", "contain", "100% 100%", "auto"):
        wp_size = "cover"
    wp_blur = int(_clamp(wp.get("blur"), 0, 32, 0))
    wp_opacity = _clamp(wp.get("opacity"), 0.05, 1.0, 1.0)
    dark_scrim = _clamp(wp.get("darkOverlay"), 0.0, 0.92, 0.42)
    light_scrim = _clamp(wp.get("lightOverlay"), 0.0, 0.92, 0.58)
    overlay_rgb = hex_to_rgb(str(wp.get("overlayColor") or dark["chromeBg"]), d_chrome_rgb)

    if wp_uri:
        blur_css = (
            f"filter: blur({wp_blur}px) !important; transform: scale(1.04) translateZ(0) !important;"
            if wp_blur > 0
            else "filter: none !important; transform: translateZ(0) !important;"
        )
        wallpaper_css = f"""
/* wallpaper layer (embedded directly, outside css custom properties) */
html::before {{
  content: "" !important;
  position: fixed !important;
  inset: 0 !important;
  z-index: 0 !important;
  pointer-events: none !important;
  opacity: {wp_opacity:.2f} !important;
  {blur_css}
  background-image: url("{_WP_PH}") !important;
  background-size: {wp_size} !important;
  background-position: {wp_pos} !important;
  background-repeat: no-repeat !important;
}}
"""
        scrim_dark_css = f"""
body:not(.theme-light)::before {{
  content: "" !important;
  position: fixed !important;
  inset: 0 !important;
  z-index: 0 !important;
  pointer-events: none !important;
  transform: translateZ(0) !important;
  background: linear-gradient(
    115deg,
    rgba({overlay_rgb}, {min(0.95, dark_scrim + 0.08):.2f}) 0%,
    rgba({overlay_rgb}, {dark_scrim:.2f}) 58%,
    rgba({overlay_rgb}, {max(0.0, dark_scrim - 0.14):.2f}) 100%
  ) !important;
}}
"""
        scrim_light_css = f"""
body.theme-light::before {{
  content: "" !important;
  position: fixed !important;
  inset: 0 !important;
  z-index: 0 !important;
  pointer-events: none !important;
  transform: translateZ(0) !important;
  background: linear-gradient(
    180deg,
    rgba({l_chrome_rgb}, {max(0.0, light_scrim - 0.10):.2f}) 0%,
    rgba({l_chrome_rgb}, {light_scrim:.2f}) 100%
  ) !important;
}}
"""
    else:
        wallpaper_css = f"""
/* solid preset background when wallpaper is disabled */
html {{
  background-color: {dark["chromeBg"]} !important;
}}
html::before {{
  content: none !important;
  background-image: none !important;
}}
"""
        scrim_dark_css = """
body:not(.theme-light)::before {
  content: none !important;
  background: none !important;
}
"""
        scrim_light_css = """
body.theme-light::before {
  content: none !important;
  background: none !important;
}
"""

    user_av_uri = resolve_image_uri(cfg["userAvatar"].get("image", ""), assets_dir)
    user_avatar_css = _avatar_css_block(
        kind="user",
        cfg=cfg["userAvatar"],
        image_uri=_USER_AV_PH if user_av_uri else "",
    )

    agent_cfg = cfg["agentAvatar"]
    if str(agent_cfg.get("mode") or "svg_star") == "image":
        agent_av_uri = resolve_image_uri(agent_cfg.get("image", ""), assets_dir)
    else:
        stops = preset["agentStarStops"]
        agent_av_uri = build_star_svg_data_uri(stops["bgStops"], stops["iconStops"])
    agent_aspect = (
        _read_image_aspect_ratio(agent_cfg.get("image", ""), assets_dir)
        if str(agent_cfg.get("style") or "").lower() == "topper"
        else 1.0
    )
    agent_avatar_css = _avatar_css_block(
        kind="agent",
        cfg=agent_cfg,
        image_uri=_AGENT_AV_PH if agent_av_uri else "",
        aspect_ratio=agent_aspect,
    )

    custom_css = str(cfg.get("customCss") or "").strip()

    css = f"""/* generated by antigravity theme studio - preset: {preset["name"]} */
:root {{
  --agy-ts-primary: {dark["primary"]};
  --agy-ts-accent: {dark["accent"]};
  --agy-ts-text: {dark["text"]};
  --agy-ts-text-muted: {dark["textMuted"]};
}}

/* dark mode antigravity & tailwind v4 design tokens */
body:not(.theme-light),
body:not(.theme-light)[data-agy-theme],
body:not(.theme-light)[data-agy-theme] .agy-inset-shell {{
  --background: transparent !important;
  --shell: transparent !important;
  --shell-canvas: transparent !important;
  --home-glow: transparent !important;
  --content: transparent !important;
  --foreground: {dark["text"]} !important;
  --primary: {dark["primary"]} !important;
  --primary-foreground: {dark["chromeBg"]} !important;
  --secondary: rgba({d_surf_rgb}, 0.72) !important;
  --secondary-foreground: {dark["text"]} !important;
  --muted: rgba({d_side_rgb}, 0.65) !important;
  --muted-foreground: {dark["textMuted"]} !important;
  --sidebar: rgba({d_side_rgb}, {sidebar_alpha:.2f}) !important;
  --sidebar-secondary: rgba({d_b1_rgb}, 0.56) !important;
  --sidebar-muted: rgba({d_side_rgb}, 0.45) !important;
  --card: rgba({d_card_rgb}, {agent_card_alpha:.2f}) !important;
  --card-border: rgba({d_border_rgb}, 0.18) !important;
  --border: rgba({d_border_rgb}, 0.14) !important;
  --nux-composer-radius: {max(12, panel_radius + 2)}px !important;
  --nux-composer-frame-radius: {max(12, panel_radius + 2)}px !important;
}}

/* light mode antigravity & tailwind v4 design tokens */
body.theme-light,
body.theme-light[data-agy-theme],
body.theme-light[data-agy-theme] .agy-inset-shell {{
  --background: transparent !important;
  --shell: transparent !important;
  --shell-canvas: transparent !important;
  --home-glow: transparent !important;
  --content: transparent !important;
  --foreground: {light["text"]} !important;
  --primary: {light["primary"]} !important;
  --primary-foreground: #ffffff !important;
  --secondary: rgba({l_surf_rgb}, 0.80) !important;
  --secondary-foreground: {light["text"]} !important;
  --muted: rgba({l_side_rgb}, 0.72) !important;
  --muted-foreground: {light["textMuted"]} !important;
  --sidebar: rgba({l_side_rgb}, {sidebar_alpha:.2f}) !important;
  --sidebar-secondary: rgba({l_bubble_rgb}, 0.76) !important;
  --sidebar-muted: rgba({l_side_rgb}, 0.58) !important;
  --card: rgba({l_card_rgb}, {min(0.96, agent_card_alpha + 0.16):.2f}) !important;
  --card-border: rgba({l_primary_rgb}, 0.16) !important;
  --border: rgba({l_primary_rgb}, 0.12) !important;
  --nux-composer-radius: {max(12, panel_radius + 2)}px !important;
  --nux-composer-frame-radius: {max(12, panel_radius + 2)}px !important;
}}

/* tailwind v4 --color-* bridge */
body:not(.theme-light),
body.theme-light {{
  --color-background: var(--background) !important;
  --color-foreground: var(--foreground) !important;
  --color-content: var(--content) !important;
  --color-primary: var(--primary) !important;
  --color-primary-foreground: var(--primary-foreground) !important;
  --color-secondary: var(--secondary) !important;
  --color-secondary-foreground: var(--secondary-foreground) !important;
  --color-muted: var(--muted) !important;
  --color-muted-foreground: var(--muted-foreground) !important;
  --color-sidebar: var(--sidebar) !important;
  --color-sidebar-secondary: var(--sidebar-secondary) !important;
  --color-sidebar-muted: var(--sidebar-muted) !important;
  --color-card: var(--card) !important;
  --color-card-border: var(--card-border) !important;
  --color-border: var(--border) !important;
}}

html {{
  background-color: {dark["chromeBg"]} !important;
  overflow: clip !important;
}}

body {{
  background: transparent !important;
  color: {dark["text"]} !important;
}}

body.theme-light {{
  background-color: transparent !important;
  color: {light["text"]} !important;
}}

{wallpaper_css}
{scrim_dark_css}
{scrim_light_css}

#root,
.agy-shell,
body > div[class*="h-screen"] {{
  position: relative;
  z-index: 1;
}}

/* keep root layout transparent while preserving browser hole cutouts */
html body #root,
html body #root > div,
html body #root > div > div,
html body .agy-shell,
html body .agy-inset-shell,
html body .agy-sheet,
html body .agy-sheet[data-sheet-inset],
html body [data-split-root],
html body [data-split-sash],
html body [data-tiling-pane],
html body [data-tiling-pane] > [data-pane-id],
html body .browser-hole-opaque:not([data-testid="conversation-list-sidebar"]):not([role="navigation"][aria-label="Sidebar"]):not([role="dialog"]):not([role="menu"]):not(.monaco-editor),
html body [data-main-content-body],
html body [data-main-content-body] > div,
html body .h-screen.w-screen,
html body .h-screen.w-screen > div:not([data-testid="title-menu-bar"]),
html body main,
html body [data-main-content-body] [class*="overflow-y-auto"]:not([role="listbox"]):not([role="menu"]):not([role="dialog"]),
html body [class*="bg-background"]:not([role="dialog"]):not([role="menu"]):not([role="listbox"]):not([class*="bg-card"]),
html body [class*="bg-content"],
html body [class*="bg-editor"] {{
  background-color: transparent !important;
  background-image: none !important;
}}

/* remove dark horizontal fade overlays above the composer and at scroll edges */
[data-main-content-body] [class*="bg-gradient-to-t"],
[data-main-content-body] [class*="bg-gradient-to-b"],
[data-main-content-body] [class*="bg-linear-to-t"],
[data-main-content-body] [class*="bg-linear-to-b"],
[data-main-content-body] [class*="from-background"],
[data-main-content-body] [class*="from-content"],
[data-main-content-body] .pointer-events-none[style*="linear-gradient"],
[data-testid="aux-pane-split"] > div:first-child .pointer-events-none[class*="bg-gradient-"],
[data-testid="aux-pane-split"] > div:first-child .pointer-events-none[class*="bg-linear-"] {{
  background: transparent !important;
  background-color: transparent !important;
  background-image: none !important;
}}

/* realign floating top icon clusters inside the 6px inset frames */
.agy-inset-shell > div.absolute.left-0.top-0.z-50 {{
  top: 6px !important;
  left: 6px !important;
}}
body:not([data-has-browser-hole="true"]) .agy-inset-shell > div.absolute.right-0.z-50 {{
  top: 4px !important;
  right: 6px !important;
  display: flex !important;
  align-items: center !important;
}}

/* keep top-right titlebar icons and side-panel toggle crisp without dark square boxes */
[data-testid="title-menu-bar"],
.agy-inset-shell > div.absolute.right-0.z-50 {{
  background: transparent !important;
  background-color: transparent !important;
  box-shadow: none !important;
  border-bottom: none !important;
}}

body:not(.theme-light) :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]) {{
  background-color: transparent !important;
  border: 1px solid transparent !important;
  border-radius: 8px !important;
  box-shadow: none !important;
}}

body:not(.theme-light) :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]):hover {{
  background-color: rgba({d_accent_rgb}, 0.18) !important;
  border-color: rgba({d_border_rgb}, 0.18) !important;
}}

body:not(.theme-light) :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]):is([aria-pressed="true"], [data-state="on"], [data-active="true"]) {{
  background-color: rgba({d_primary_rgb}, 0.20) !important;
  border-color: rgba({d_primary_rgb}, 0.36) !important;
}}

body.theme-light :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]) {{
  background-color: transparent !important;
  border: 1px solid transparent !important;
  border-radius: 8px !important;
  box-shadow: none !important;
}}

body.theme-light :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]):hover {{
  background-color: rgba({l_primary_rgb}, 0.12) !important;
  border-color: rgba({l_primary_rgb}, 0.16) !important;
}}

body.theme-light :is([data-testid="title-menu-bar"], .agy-inset-shell > div.absolute.right-0.z-50, [data-main-content-header]) :is(button, [role="button"]):is([aria-pressed="true"], [data-state="on"], [data-active="true"]) {{
  background-color: rgba({l_primary_rgb}, 0.18) !important;
  border-color: rgba({l_primary_rgb}, 0.32) !important;
}}

/* unified left sidebar panel (outer container only, no split light/dark boxes) */
:is([data-testid="conversation-list-sidebar"], [data-testid="settings-sidebar"], div[role="navigation"][aria-label="Sidebar"]):not([role="navigation"] [data-testid="conversation-list-sidebar"]) {{
  backdrop-filter: none !important;
  -webkit-backdrop-filter: none !important;
  border-radius: {panel_radius}px !important;
  margin: 6px 0 6px 6px !important;
  width: calc(100% - 6px) !important;
  height: calc(100% - 12px) !important;
  overflow: hidden !important;
}}

body:not(.theme-light) :is([data-testid="conversation-list-sidebar"], [data-testid="settings-sidebar"], div[role="navigation"][aria-label="Sidebar"]):not([role="navigation"] [data-testid="conversation-list-sidebar"]) {{
  background-image: linear-gradient(180deg, rgba({d_side_rgb}, {min(0.92, sidebar_alpha + 0.12):.2f}) 0%, rgba({d_side_rgb}, {sidebar_alpha:.2f}) 55%, rgba({d_side_rgb}, {min(0.92, sidebar_alpha + 0.12):.2f}) 100%) !important;
  background-color: transparent !important;
  border: 1px solid rgba({d_border_rgb}, 0.16) !important;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.22) !important;
  {glass_blur_css}
}}

body.theme-light :is([data-testid="conversation-list-sidebar"], [data-testid="settings-sidebar"], div[role="navigation"][aria-label="Sidebar"]):not([role="navigation"] [data-testid="conversation-list-sidebar"]) {{
  background-image: linear-gradient(180deg, rgba({l_side_rgb}, {min(0.92, sidebar_alpha + 0.16):.2f}) 0%, rgba({l_side_rgb}, {min(0.90, sidebar_alpha + 0.06):.2f}) 55%, rgba({l_side_rgb}, {min(0.92, sidebar_alpha + 0.16):.2f}) 100%) !important;
  background-color: transparent !important;
  border: 1px solid rgba({l_primary_rgb}, 0.16) !important;
  box-shadow: 0 4px 18px rgba({l_primary_rgb}, 0.08) !important;
  {glass_blur_css}
}}

/* strip nested duplicate backgrounds, borders, and edge masks inside sidebar */
div[role="navigation"][aria-label="Sidebar"] [data-testid="conversation-list-sidebar"],
div[role="navigation"][aria-label="Sidebar"] [class~="bg-sidebar"],
[data-testid="conversation-list-sidebar"] [class~="bg-sidebar"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [class~="bg-card"]:not(button):not([role="button"]):not(a) {{
  background: transparent !important;
  background-color: transparent !important;
  background-image: none !important;
  border: none !important;
  border-right: none !important;
  box-shadow: none !important;
  backdrop-filter: none !important;
  -webkit-backdrop-filter: none !important;
}}

:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) *,
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) *::before,
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) *::after {{
  -webkit-mask-image: none !important;
  mask-image: none !important;
}}

:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) [style*="linear-gradient"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [style*="linear-gradient"],
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) [class*="bg-gradient-"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [class*="bg-gradient-"],
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) [class*="bg-linear-"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [class*="bg-linear-"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [class*="from-sidebar"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) [class*="from-background"],
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) div[class*="absolute"],
:is([data-testid="conversation-row-sidebar"], .agy-sidebar-row) div[class*="pointer-events-none"],
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) .agy-row-actions,
:is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) .agy-row-actions::before,
.agy-sidebar-row .agy-row-actions,
.agy-sidebar-row .agy-row-actions::before {{
  background: transparent !important;
  background-color: transparent !important;
  background-image: none !important;
}}

/* sidebar sticky section headers, dividers, nav pills, and conversation rows */
body:not(.theme-light) :is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) div[class*="sticky"] {{
  background-color: rgba({d_side_rgb}, {min(0.90, sidebar_alpha + 0.22):.2f}) !important;
  border: none !important;
  border-radius: 6px !important;
  z-index: 2 !important;
}}

body.theme-light :is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) div[class*="sticky"] {{
  background-color: rgba({l_side_rgb}, {min(0.94, sidebar_alpha + 0.24):.2f}) !important;
  border: none !important;
  border-radius: 6px !important;
  z-index: 2 !important;
}}

body:not(.theme-light) div[role="navigation"][aria-label="Sidebar"] > div.h-px.shrink-0 {{
  background-color: rgba({d_border_rgb}, 0.14) !important;
}}

body.theme-light div[role="navigation"][aria-label="Sidebar"] > div.h-px.shrink-0 {{
  background-color: rgba({l_primary_rgb}, 0.14) !important;
}}

body:not(.theme-light) div[role="navigation"][aria-label="Sidebar"] :is([data-testid="automations-button"], a[href*="customizations"], [data-testid="settings-button"]):not([class*="bg-sidebar-secondary"]) {{
  background-color: transparent !important;
  border: 1px solid transparent !important;
  border-radius: 8px !important;
}}

body:not(.theme-light) div[role="navigation"][aria-label="Sidebar"] :is([data-testid="automations-button"], a[href*="customizations"], [data-testid="settings-button"]):hover {{
  background-color: rgba({d_accent_rgb}, 0.16) !important;
  border-color: rgba({d_border_rgb}, 0.18) !important;
}}

body.theme-light div[role="navigation"][aria-label="Sidebar"] :is([data-testid="automations-button"], a[href*="customizations"], [data-testid="settings-button"]):not([class*="bg-sidebar-secondary"]) {{
  background-color: transparent !important;
  border: 1px solid transparent !important;
  border-radius: 8px !important;
}}

body.theme-light div[role="navigation"][aria-label="Sidebar"] :is([data-testid="automations-button"], a[href*="customizations"], [data-testid="settings-button"]):hover {{
  background-color: rgba({l_primary_rgb}, 0.10) !important;
  border-color: rgba({l_primary_rgb}, 0.16) !important;
}}

body:not(.theme-light) div[role="navigation"][aria-label="Sidebar"] :is(a, button, [role="button"])[class*="bg-card"]:not([data-project-card="true"]) {{
  background: linear-gradient(135deg, rgba({d_b1_rgb}, 0.84), rgba({d_b2_rgb}, 0.78)) !important;
  border: 1px solid rgba({d_accent_rgb}, 0.42) !important;
  border-radius: 10px !important;
  color: {dark["text"]} !important;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.20) !important;
}}

body:not(.theme-light) div[role="navigation"][aria-label="Sidebar"] :is(a, button, [role="button"])[class*="bg-card"]:not([data-project-card="true"]):hover {{
  border-color: rgba({d_primary_rgb}, 0.78) !important;
}}

body.theme-light div[role="navigation"][aria-label="Sidebar"] :is(a, button, [role="button"])[class*="bg-card"]:not([data-project-card="true"]) {{
  background: linear-gradient(135deg, rgba({l_bubble_rgb}, 0.92), rgba({l_card_rgb}, 0.92)) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.28) !important;
  border-radius: 10px !important;
  color: {light["text"]} !important;
}}

body:not(.theme-light) :is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) :is([class~="bg-sidebar-secondary"], [data-selected="true"]) {{
  background-color: rgba({d_b1_rgb}, 0.56) !important;
  border: 1px solid rgba({d_primary_rgb}, 0.46) !important;
  border-radius: 8px !important;
  box-shadow: none !important;
}}

body.theme-light :is([data-testid="conversation-list-sidebar"], div[role="navigation"][aria-label="Sidebar"]) :is([class~="bg-sidebar-secondary"], [data-selected="true"]) {{
  background-color: rgba({l_bubble_rgb}, 0.78) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.36) !important;
  border-radius: 8px !important;
  box-shadow: none !important;
}}

body:not(.theme-light) :is([data-testid="conversation-row-sidebar"], .agy-sidebar-row):hover {{
  background-color: rgba({d_border_rgb}, 0.12) !important;
  border-radius: 8px !important;
}}

body.theme-light :is([data-testid="conversation-row-sidebar"], .agy-sidebar-row):hover {{
  background-color: rgba({l_primary_rgb}, 0.08) !important;
  border-radius: 8px !important;
}}

/* dark theme center chat pane, right side panel, header, and chat cards */
html body:not(.theme-light) .agy-sheet[data-sheet-inset] [data-testid="aux-pane-split"] > div:first-child > div.browser-hole-opaque {{
  margin: 6px !important;
  width: calc(100% - 12px) !important;
  height: calc(100% - 12px) !important;
  background-color: rgba({d_surf_rgb}, {panel_alpha:.2f}) !important;
  border: 1px solid rgba({d_border_rgb}, 0.18) !important;
  border-radius: {panel_radius}px !important;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.22) !important;
  overflow: hidden !important;
  {glass_blur_css}
}}

body:not(.theme-light):not([data-has-browser-hole="true"]) .browser-hole-ancestor[data-side-panel-focus-scope="true"]:not([data-has-browser-hole="true"]) {{
  background-color: rgba({d_surf_rgb}, {panel_alpha:.2f}) !important;
  border: 1px solid rgba({d_border_rgb}, 0.18) !important;
  border-radius: {panel_radius}px !important;
  margin: 6px 6px 6px 0 !important;
  width: calc(100% - 6px) !important;
  height: calc(100% - 12px) !important;
  overflow: hidden !important;
  {glass_blur_css}
}}

html body .agy-sheet[data-sheet-inset] [data-main-content-body] {{
  margin: 0 !important;
  border-radius: 0 !important;
  border: none !important;
  background-color: transparent !important;
  box-shadow: none !important;
}}

html body:not(.theme-light) [data-main-content-header] {{
  min-height: 38px !important;
  padding-top: 0 !important;
  padding-bottom: 0 !important;
  display: flex !important;
  align-items: center !important;
  background-color: rgba({d_surf_rgb}, {max(0.15, panel_alpha - 0.15):.2f}) !important;
  border-bottom: 1px solid rgba({d_border_rgb}, 0.12) !important;
}}

body:not(.theme-light) .leading-relaxed,
body:not(.theme-light) [class*="prose"],
body:not(.theme-light) [data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] > [data-markdown-root],
body:not(.theme-light) .code-block {{
  position: relative !important;
  z-index: 1 !important;
  background-color: rgba({d_card_rgb}, {agent_card_alpha:.2f}) !important;
  border: 1px solid rgba({d_border_rgb}, 0.18) !important;
  border-radius: {max(8, panel_radius - 2)}px !important;
  padding: 12px 16px !important;
  line-height: 1.62 !important;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.18) !important;
}}

body:not(.theme-light) :is(.agy-user-bubble, [data-testid="user-message-bubble"], [class*="group/user-input-step"] [class*="bg-card-border"] > [class~="bg-card"], [data-testid="user-input-step"] [class*="bg-card-border"] > [class~="bg-card"]) {{
  position: relative !important;
  z-index: 1 !important;
  overflow: hidden !important;
  background: linear-gradient(135deg, rgba({d_b1_rgb}, {bubble_alpha:.2f}), rgba({d_b2_rgb}, {max(0.15, bubble_alpha - 0.06):.2f})) !important;
  border: 1px solid rgba({d_accent_rgb}, 0.30) !important;
  border-radius: {max(10, panel_radius)}px !important;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 2px 10px rgba(0, 0, 0, 0.14) !important;
}}

/* dark composer frame & translucent inner card */
body:not(.theme-light) :is(.surface-composer, [class~="p-px"][class~="bg-card-border"]:not(.agy-user-bubble-frame)) {{
  position: relative !important;
  background-color: transparent !important;
  background-image: linear-gradient(135deg, rgba({d_accent_rgb}, 0.50) 0%, rgba({d_border_rgb}, 0.30) 50%, rgba({d_primary_rgb}, 0.48) 100%) !important;
  border: none !important;
  padding: 1px !important;
  border-radius: {max(12, panel_radius + 2)}px !important;
  overflow: hidden !important;
  box-shadow: 0 4px 18px rgba(0, 0, 0, 0.20) !important;
}}

body:not(.theme-light) :is(.surface-composer, [class~="p-px"][class~="bg-card-border"]:not(.agy-user-bubble-frame)):focus-within {{
  background-image: linear-gradient(135deg, rgba({d_accent_rgb}, 0.72) 0%, rgba({d_border_rgb}, 0.44) 50%, rgba({d_primary_rgb}, 0.72) 100%) !important;
}}

body:not(.theme-light) :is(.surface-composer > .surface-composer-card, [class~="p-px"][class~="bg-card-border"]:not(.agy-user-bubble-frame) > [class~="bg-card"]),
body:not(.theme-light) [data-testid="composer-container"],
body:not(.theme-light) [data-testid="chat-input-container"] {{
  background-color: rgba({d_surf_rgb}, {min(0.90, panel_alpha + 0.16):.2f}) !important;
  border: none !important;
  border-radius: {max(11, panel_radius + 1)}px !important;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08) !important;
}}

/* light theme center chat pane, right side panel, header, and chat bubbles */
html body.theme-light .agy-sheet[data-sheet-inset] [data-testid="aux-pane-split"] > div:first-child > div.browser-hole-opaque {{
  margin: 6px !important;
  width: calc(100% - 12px) !important;
  height: calc(100% - 12px) !important;
  background-color: rgba({l_surf_rgb}, {min(0.92, panel_alpha + 0.12):.2f}) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.18) !important;
  border-radius: {panel_radius}px !important;
  box-shadow: 0 4px 20px rgba({l_primary_rgb}, 0.08) !important;
  overflow: hidden !important;
  {glass_blur_css}
}}

body.theme-light:not([data-has-browser-hole="true"]) .browser-hole-ancestor[data-side-panel-focus-scope="true"]:not([data-has-browser-hole="true"]) {{
  background-color: rgba({l_surf_rgb}, {min(0.92, panel_alpha + 0.12):.2f}) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.18) !important;
  border-radius: {panel_radius}px !important;
  margin: 6px 6px 6px 0 !important;
  width: calc(100% - 6px) !important;
  height: calc(100% - 12px) !important;
  overflow: hidden !important;
  {glass_blur_css}
}}

html body.theme-light [data-main-content-header] {{
  min-height: 38px !important;
  padding-top: 0 !important;
  padding-bottom: 0 !important;
  display: flex !important;
  align-items: center !important;
  background-color: rgba({l_side_rgb}, {min(0.85, panel_alpha + 0.08):.2f}) !important;
  border-bottom: 1px solid rgba({l_primary_rgb}, 0.12) !important;
}}

body.theme-light .leading-relaxed,
body.theme-light [class*="prose"],
body.theme-light [data-testid="agent-response"] [data-step-list] > div[class~="px-2"][class~="py-1"] > [data-markdown-root],
body.theme-light .code-block {{
  position: relative !important;
  z-index: 1 !important;
  background-color: rgba({l_card_rgb}, {min(0.96, agent_card_alpha + 0.16):.2f}) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.16) !important;
  border-radius: {max(8, panel_radius - 2)}px !important;
  padding: 12px 16px !important;
  line-height: 1.62 !important;
  box-shadow: 0 2px 12px rgba({l_primary_rgb}, 0.08) !important;
}}

body.theme-light :is(.agy-user-bubble, [data-testid="user-message-bubble"], [class*="group/user-input-step"] [class*="bg-card-border"] > [class~="bg-card"], [data-testid="user-input-step"] [class*="bg-card-border"] > [class~="bg-card"]) {{
  position: relative !important;
  z-index: 1 !important;
  overflow: hidden !important;
  background-color: rgba({l_bubble_rgb}, {bubble_alpha:.2f}) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.24) !important;
  border-radius: {max(10, panel_radius)}px !important;
  box-shadow: 0 4px 12px rgba({l_primary_rgb}, 0.08) !important;
}}

/* light composer frame & translucent inner card */
body.theme-light :is(.surface-composer, [class~="p-px"][class~="bg-card-border"]:not(.agy-user-bubble-frame)) {{
  position: relative !important;
  background-color: transparent !important;
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.65) 0%, rgba({l_primary_rgb}, 0.26) 100%) !important;
  border: none !important;
  padding: 1px !important;
  border-radius: {max(12, panel_radius + 2)}px !important;
  overflow: hidden !important;
  box-shadow: 0 4px 14px rgba({l_primary_rgb}, 0.08) !important;
}}

body.theme-light :is(.surface-composer > .surface-composer-card, [class~="p-px"][class~="bg-card-border"]:not(.agy-user-bubble-frame) > [class~="bg-card"]),
body.theme-light [data-testid="composer-container"],
body.theme-light [data-testid="chat-input-container"] {{
  background-color: rgba({l_card_rgb}, {min(0.94, panel_alpha + 0.26):.2f}) !important;
  border: none !important;
  border-radius: {max(11, panel_radius + 1)}px !important;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.55) !important;
}}

/* prevent nested prose wrappers and user bubbles from stacking double cards */
.leading-relaxed .leading-relaxed,
.leading-relaxed [class*="prose"],
[class*="prose"] .leading-relaxed,
[class*="prose"] [class*="prose"],
[data-markdown-root] .leading-relaxed,
[data-markdown-root] [class*="prose"],
[data-testid="user-input-step"] .leading-relaxed,
[class*="user-input-step"] .leading-relaxed,
.agy-user-bubble .leading-relaxed {{
  background: transparent !important;
  background-color: transparent !important;
  border: none !important;
  box-shadow: none !important;
  backdrop-filter: none !important;
  -webkit-backdrop-filter: none !important;
  padding: 0 !important;
}}

/* contrast protection for send button & voice pill when --background is transparent */
body:not(.theme-light) .text-background,
body:not(.theme-light) [data-testid="voice-live-pill"]:not([class*="bg-red"]),
body:not(.theme-light) [data-testid="voice-live-pill"]:not([class*="bg-red"]) button,
body:not(.theme-light) [data-testid="voice-live-pill"]:not([class*="bg-red"]) svg,
body:not(.theme-light) [data-testid="voice-start-button"],
body:not(.theme-light) [data-testid="voice-start-button"] svg {{
  color: {dark["chromeBg"]} !important;
}}

body.theme-light .text-background,
body.theme-light [data-testid="voice-live-pill"]:not([class*="bg-red"]),
body.theme-light [data-testid="voice-live-pill"]:not([class*="bg-red"]) button,
body.theme-light [data-testid="voice-live-pill"]:not([class*="bg-red"]) svg,
body.theme-light [data-testid="voice-start-button"],
body.theme-light [data-testid="voice-start-button"] svg {{
  color: #ffffff !important;
}}

body:not(.theme-light) [data-testid="voice-live-pill"]:not([class*="bg-red"]),
body:not(.theme-light) button[data-testid="send-button"]:not(:disabled),
body:not(.theme-light) button[data-tooltip-id*="input-send-button"]:not([data-tooltip-id*="record"]):not([data-tooltip-id*="cancel"]):not(:disabled) {{
  background-color: var(--primary) !important;
  color: var(--primary-foreground) !important;
  border-radius: 9999px !important;
}}

body.theme-light [data-testid="voice-live-pill"]:not([class*="bg-red"]),
body.theme-light button[data-testid="send-button"]:not(:disabled),
body.theme-light button[data-tooltip-id*="input-send-button"]:not([data-tooltip-id*="record"]):not([data-tooltip-id*="cancel"]):not(:disabled) {{
  background-color: var(--primary) !important;
  color: var(--primary-foreground) !important;
  border-radius: 9999px !important;
}}

/* high-contrast popovers, slash menus, listboxes, and dialogs */
body:not(.theme-light) :is([role="menu"]:not(:empty), [role="listbox"]:not(:empty), [role="dialog"], [role="alertdialog"], .agy-overlay, .surface-glass) {{
  background-color: rgba({d_side_rgb}, 0.94) !important;
  border: 1px solid rgba({d_border_rgb}, 0.22) !important;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52) !important;
  border-radius: 12px !important;
}}

body.theme-light :is([role="menu"]:not(:empty), [role="listbox"]:not(:empty), [role="dialog"], [role="alertdialog"], .agy-overlay, .surface-glass) {{
  background-color: rgba({l_card_rgb}, 0.96) !important;
  border: 1px solid rgba({l_primary_rgb}, 0.18) !important;
  box-shadow: 0 14px 32px rgba({l_primary_rgb}, 0.14) !important;
  border-radius: 12px !important;
}}

/* user bubble frame reset so peeking avatar renders cleanly */
body .agy-user-bubble-frame,
body [class*="group/user-input-step"] [class*="bg-card-border"],
body [data-testid="user-input-step"] [class*="bg-card-border"] {{
  position: relative !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  isolation: isolate !important;
}}

/* hide legacy top-bar hud element if a previous loader injected it */
#agy-theme-hud,
#agy-theme-hud-pop {{
  display: none !important;
}}

{agent_avatar_css}
{user_avatar_css}

/* subtle accent scrollbars */
body:not(.theme-light) ::-webkit-scrollbar-thumb {{
  background: rgba({d_primary_rgb}, 0.34);
  border-radius: 999px;
}}
body:not(.theme-light) ::-webkit-scrollbar-thumb:hover {{
  background: rgba({d_primary_rgb}, 0.58);
}}

/* custom user css */
{custom_css}
"""
    _check_balanced_braces(css)
    if wp_uri:
        css = css.replace(_WP_PH, wp_uri)
    if user_av_uri:
        css = css.replace(_USER_AV_PH, user_av_uri)
    if agent_av_uri:
        css = css.replace(_AGENT_AV_PH, agent_av_uri)
    return css.strip() + "\n"
