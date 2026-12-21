#!/usr/bin/env python3
"""Generate standardized rounded SVG credential/company cards, bespoke flat
micro-badges, and a dark/light GitHub preview page.

Uses only the Python standard library + Pillow (PIL).
"""

from __future__ import annotations

import base64
import io
import math
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = REPO_ROOT / "raw-logos"
OUT_LOGOS_DIR = REPO_ROOT / "assets" / "logos"
OUT_BADGES_DIR = REPO_ROOT / "assets" / "badges"
PREVIEW_HTML = REPO_ROOT / "preview-logos.html"

# Mirror generated logo cards into the Next.js portfolio repo when present
PORTFOLIO_PUBLIC_LOGOS = REPO_ROOT.parent / "GitHub-interactive" / "public" / "logos"


def encode_image_png(im: Image.Image, max_height: int = 192) -> tuple[str, int, int]:
    """Lanczos-resize keeping aspect ratio and return (base64_png, w, h)."""
    w, h = im.size
    if h > max_height:
        scale = max_height / h
        im = im.resize((max(1, round(w * scale)), max_height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii"), im.width, im.height


def trim_alpha(im: Image.Image, pad: int = 4) -> Image.Image:
    """Trim transparent margins from an RGBA image with small safety padding."""
    rgba = im.convert("RGBA")
    bbox = rgba.getbbox()
    if not bbox:
        return rgba
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(rgba.width, x1 + pad)
    y1 = min(rgba.height, y1 + pad)
    return rgba.crop((x0, y0, x1, y1))


def smart_crop_bg(
    im: Image.Image,
    dist_threshold: float = 28.0,
    pad_x: int = 24,
    pad_y: int = 18,
    min_aspect: float | None = None,
) -> Image.Image:
    """Crop excess uniform background border while preserving generous breathing room."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    br, bg, bb = px[0, 0]

    min_x, min_y = w, h
    max_x, max_y = 0, 0
    found = False
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            d = math.sqrt((r - br) ** 2 + (g - bg) ** 2 + (b - bb) ** 2)
            if d > dist_threshold:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
                found = True

    if not found:
        return rgb

    x0 = max(0, min_x - pad_x)
    y0 = max(0, min_y - pad_y)
    x1 = min(w, max_x + 1 + pad_x)
    y1 = min(h, max_y + 1 + pad_y)

    # Optionally widen horizontally so a square icon tile reads nicely inside a wide card
    if min_aspect is not None:
        cw, ch = x1 - x0, y1 - y0
        target_w = int(round(ch * min_aspect))
        if cw < target_w and target_w <= w:
            extra = target_w - cw
            left = extra // 2
            right = extra - left
            x0 = max(0, x0 - left)
            x1 = min(w, x1 + right)
            if x1 - x0 < target_w:
                if x0 == 0:
                    x1 = min(w, target_w)
                elif x1 == w:
                    x0 = max(0, w - target_w)

    return rgb.crop((x0, y0, x1, y1))


def smart_crop_bright_foreground(
    im: Image.Image,
    luma_threshold: int = 215,
    pad_x: int = 44,
    pad_y: int = 28,
    min_aspect: float | None = None,
) -> Image.Image:
    """Crop based on bright/white foreground artwork (ideal for gradient backgrounds)."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()

    min_x, min_y = w, h
    max_x, max_y = 0, 0
    found = False
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            if r >= luma_threshold and g >= luma_threshold and b >= luma_threshold:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
                found = True

    if not found:
        return rgb

    x0 = max(0, min_x - pad_x)
    y0 = max(0, min_y - pad_y)
    x1 = min(w, max_x + 1 + pad_x)
    y1 = min(h, max_y + 1 + pad_y)

    if min_aspect is not None:
        cw, ch = x1 - x0, y1 - y0
        target_w = int(round(ch * min_aspect))
        if cw < target_w and target_w <= w:
            extra = target_w - cw
            left = extra // 2
            right = extra - left
            x0 = max(0, x0 - left)
            x1 = min(w, x1 + right)
            if x1 - x0 < target_w:
                if x0 == 0:
                    x1 = min(w, target_w)
                elif x1 == w:
                    x0 = max(0, w - target_w)

    return rgb.crop((x0, y0, x1, y1))


def fit_box(src_w: int, src_h: int, bx: float, by: float, bw: float, bh: float) -> tuple[float, float, float, float]:
    """Compute centered aspect-ratio-preserving rect inside (bx, by, bw, bh)."""
    scale = min(bw / src_w, bh / src_h)
    dw = src_w * scale
    dh = src_h * scale
    dx = bx + (bw - dw) / 2.0
    dy = by + (bh - dh) / 2.0
    return dx, dy, dw, dh


def card_shell(width: int, height: int, title: str, inner: str, defs: str = "") -> str:
    defs_block = f"\n  <defs>\n{defs}\n  </defs>" if defs.strip() else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{escape_xml(title)}">'
        f"\n  <title>{escape_xml(title)}</title>"
        f"{defs_block}\n"
        f'  <rect x="0.75" y="0.75" width="{width - 1.5:.2f}" height="{height - 1.5:.2f}" '
        f'rx="14" ry="14" fill="#FFFFFF" stroke="#E4E4E7" stroke-width="1.5" />\n'
        f"{inner}\n"
        f"</svg>\n"
    )


def escape_xml(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_kfupm() -> str:
    raw_svg = (RAW_DIR / "KFUPM.svg").read_text(encoding="utf-8")
    vb_match = re.search(r'viewBox="([^"]+)"', raw_svg)
    view_box = vb_match.group(1) if vb_match else "0 0 3756 1356"
    paths = re.findall(r"<path[^>]*/>", raw_svg)
    paths_joined = "\n    ".join(
        p.replace('class="s0"', 'fill="#115f66"') for p in paths
    )
    inner = (
        f'  <svg x="20" y="14" width="260" height="56" viewBox="{view_box}" '
        f'preserveAspectRatio="xMidYMid meet">\n    {paths_joined}\n  </svg>'
    )
    return card_shell(300, 84, "King Fahd University of Petroleum & Minerals (KFUPM)", inner)


def build_sdaia_kaust() -> str:
    sdaia = trim_alpha(Image.open(RAW_DIR / "SDAIA.svg.png"), pad=4)
    kaust = trim_alpha(Image.open(RAW_DIR / "kaust-academy-logo.png"), pad=4)
    sdaia_b64, _, _ = encode_image_png(sdaia, max_height=180)
    kaust_b64, _, _ = encode_image_png(kaust, max_height=180)
    inner = (
        f'  <image href="data:image/png;base64,{sdaia_b64}" '
        f'x="12" y="12" width="90" height="60" preserveAspectRatio="xMidYMid meet" />\n'
        f'  <line x1="110" y1="20" x2="110" y2="64" stroke="#E4E4E7" stroke-width="1.25" />\n'
        f'  <image href="data:image/png;base64,{kaust_b64}" '
        f'x="118" y="12" width="90" height="60" preserveAspectRatio="xMidYMid meet" />'
    )
    return card_shell(220, 84, "SDAIA & KAUST Academy", inner)


def build_aws() -> str:
    # Crisp, minimal vector AWS Certified mark (#232F3E wordmark + #FF9900 smile arrow)
    inner = (
        '  <g transform="translate(85, 42)">\n'
        '    <text x="0" y="-1" text-anchor="middle" '
        'font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="31" font-weight="800" letter-spacing="-0.04em" fill="#232F3E">aws</text>\n'
        '    <path d="M -29 7.5 Q 0 18 28 7.5" fill="none" stroke="#FF9900" '
        'stroke-width="3.2" stroke-linecap="round" />\n'
        '    <path d="M 22 4.8 L 30.2 6.8 L 25.5 13.8" fill="none" stroke="#FF9900" '
        'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" />\n'
        '    <text x="0" y="27" text-anchor="middle" '
        'font-family="JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace" '
        'font-size="8.5" font-weight="700" letter-spacing="0.18em" fill="#52525B">CERTIFIED</text>\n'
        '  </g>'
    )
    return card_shell(170, 84, "AWS Certified Cloud Practitioner", inner)


def rgb_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def build_amana() -> str:
    raw = Image.open(RAW_DIR / "Amana.png").convert("RGB")
    bg_hex = rgb_hex(raw.getpixel((0, 0)))
    cropped = smart_crop_bg(raw, dist_threshold=28.0, pad_x=16, pad_y=12)
    b64, iw, ih = encode_image_png(cropped, max_height=180)
    px, py, pw, ph = 16.0, 11.0, 168.0, 62.0
    dx, dy, dw, dh = fit_box(iw, ih, px + 8, py + 4, pw - 16, ph - 8)
    defs = (
        f'    <clipPath id="amana-clip">\n'
        f'      <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="9" ry="9" />\n'
        f'    </clipPath>'
    )
    inner = (
        f'  <g clip-path="url(#amana-clip)">\n'
        f'    <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="{bg_hex}" />\n'
        f'    <image href="data:image/png;base64,{b64}" '
        f'x="{dx:.2f}" y="{dy:.2f}" width="{dw:.2f}" height="{dh:.2f}" '
        f'preserveAspectRatio="xMidYMid meet" />\n'
        f'  </g>'
    )
    return card_shell(200, 84, "Amana Cooperative Insurance", inner, defs=defs)


def build_smartmind() -> str:
    raw = Image.open(RAW_DIR / "SmartMind.jpg").convert("RGB")
    tl_hex = rgb_hex(raw.getpixel((0, 0)))
    br_hex = rgb_hex(raw.getpixel((raw.width - 1, raw.height - 1)))
    cropped = smart_crop_bright_foreground(raw, luma_threshold=220, pad_x=20, pad_y=16)
    b64, iw, ih = encode_image_png(cropped, max_height=180)
    px, py, pw, ph = 16.0, 11.0, 168.0, 62.0
    dx, dy, dw, dh = fit_box(iw, ih, px + 8, py + 4, pw - 16, ph - 8)
    defs = (
        f'    <linearGradient id="sm-bg" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{tl_hex}" />\n'
        f'      <stop offset="100%" stop-color="{br_hex}" />\n'
        f'    </linearGradient>\n'
        f'    <clipPath id="smartmind-clip">\n'
        f'      <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="9" ry="9" />\n'
        f'    </clipPath>'
    )
    inner = (
        f'  <g clip-path="url(#smartmind-clip)">\n'
        f'    <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="url(#sm-bg)" />\n'
        f'    <image href="data:image/png;base64,{b64}" '
        f'x="{dx:.2f}" y="{dy:.2f}" width="{dw:.2f}" height="{dh:.2f}" '
        f'preserveAspectRatio="xMidYMid meet" />\n'
        f'  </g>'
    )
    return card_shell(200, 84, "Smart Mind", inner, defs=defs)


def build_moueen() -> str:
    inner = (
        '  <g transform="translate(27, 23)">\n'
        '    <!-- Minimalist medical/health emblem -->\n'
        '    <rect x="0" y="0" width="38" height="38" rx="10" fill="#ECFDF5" stroke="#A7F3D0" stroke-width="1.2" />\n'
        '    <path d="M 19 9.5 V 28.5 M 9.5 19 H 28.5" stroke="#059669" stroke-width="3.2" stroke-linecap="round" opacity="0.24" />\n'
        '    <path d="M 8 19 H 14 L 16.8 13 L 20.6 25 L 23.8 16.5 L 26 19 H 30" fill="none" stroke="#059669" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" />\n'
        '    <!-- Bilingual Wordmark -->\n'
        '    <text x="50" y="21" font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="18.5" font-weight="800" letter-spacing="0.06em" fill="#09090B">MOUEEN</text>\n'
        '    <text x="50.5" y="33.5" font-family="JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace" '
        'font-size="8.5" font-weight="600" letter-spacing="0.08em" fill="#059669">HEALTH · مُعين</text>\n'
        '  </g>'
    )
    return card_shell(180, 84, "MOUEEN Health Platform", inner)


def build_tawseel() -> str:
    tawseel_path = RAW_DIR / "Tawseel.jfif"
    if tawseel_path.exists():
        raw = Image.open(tawseel_path).convert("RGB")
        bg_hex = rgb_hex(raw.getpixel((0, 0)))
        cropped = smart_crop_bright_foreground(raw, luma_threshold=220, pad_x=18, pad_y=16)
        b64, iw, ih = encode_image_png(cropped, max_height=180)
        px, py, pw, ph = 16.0, 11.0, 148.0, 62.0
        dx, dy, dw, dh = fit_box(iw, ih, px + 8, py + 4, pw - 16, ph - 8)
        defs = (
            f'    <clipPath id="tawseel-clip">\n'
            f'      <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="9" ry="9" />\n'
            f'    </clipPath>'
        )
        inner = (
            f'  <g clip-path="url(#tawseel-clip)">\n'
            f'    <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" fill="{bg_hex}" />\n'
            f'    <image href="data:image/png;base64,{b64}" '
            f'x="{dx:.2f}" y="{dy:.2f}" width="{dw:.2f}" height="{dh:.2f}" '
            f'preserveAspectRatio="xMidYMid meet" />\n'
            f'  </g>'
        )
        return card_shell(180, 84, "Tawseel", inner, defs=defs)

    # Clean vector wordmark fallback
    inner = (
        '  <g transform="translate(90, 42)">\n'
        '    <text x="0" y="3" text-anchor="middle" '
        'font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="19" font-weight="800" letter-spacing="0.05em" fill="#09090B">TAWSEEL</text>\n'
        '    <text x="0" y="18" text-anchor="middle" '
        'font-family="JetBrains Mono, ui-monospace, monospace" '
        'font-size="8.5" font-weight="600" letter-spacing="0.14em" fill="#E11D48">LOGISTICS</text>\n'
        '  </g>'
    )
    return card_shell(180, 84, "Tawseel", inner)


def make_badge(
    label: str,
    bg_color: str,
    text_color: str,
    icon_svg: str,
    icon_width: int = 16,
    extra_pad: int = 6,
) -> str:
    """Build a crisp flat micro-badge matching Shields.io style=flat at height=26."""
    # Estimate text width accurately for DejaVu Sans / Verdana / Inter at 13px
    approx_text_w = 0.0
    for ch in label:
        if ch in "ilI.,'|:! ":
            approx_text_w += 4.3
        elif ch in "MWmw@%":
            approx_text_w += 10.2
        elif ch.isupper():
            approx_text_w += 8.6
        else:
            approx_text_w += 7.4
    text_w = math.ceil(approx_text_w)
    left_pad = 9
    gap = 6
    right_pad = 10 + extra_pad
    total_w = left_pad + icon_width + gap + text_w + right_pad
    text_x = left_pad + icon_width + gap
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="26" '
        f'viewBox="0 0 {total_w} 26" role="img" aria-label="{escape_xml(label)}">\n'
        f'  <title>{escape_xml(label)}</title>\n'
        f'  <rect width="{total_w}" height="26" rx="4" fill="{bg_color}" />\n'
        f'  <g transform="translate({left_pad}, 5)">\n'
        f'    {icon_svg}\n'
        f'  </g>\n'
        f'  <text x="{text_x}" y="17.2" '
        f'font-family="Verdana, Geneva, DejaVu Sans, Inter, sans-serif" '
        f'font-size="12.5" font-weight="600" fill="{text_color}">{escape_xml(label)}</text>\n'
        f'</svg>\n'
    )


def build_badges() -> dict[str, str]:
    return {
        "aws.svg": make_badge(
            "AWS",
            "#232F3E",
            "#FFFFFF",
            '<path d="M2 10.2 Q8 14.5 14 10.2" fill="none" stroke="#FF9900" stroke-width="1.8" stroke-linecap="round"/>'
            '<path d="M11.7 9.1 L14.5 9.9 L13.1 12.6" fill="none" stroke="#FF9900" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'
            '<path d="M4.2 7.8 C3.1 7.8 2.4 7 2.4 6 C2.4 5.1 3.1 4.4 4 4.3 C4.4 2.8 5.7 2 7.2 2 C8.9 2 10.2 3.1 10.5 4.7 C11.7 4.8 12.6 5.6 12.6 6.6 C12.6 7.3 12 7.8 11.2 7.8 Z" fill="#FFFFFF"/>',
            extra_pad=0,
        ),
        "oracle.svg": make_badge(
            "Oracle DB",
            "#C74634",
            "#FFFFFF",
            '<rect x="1" y="3.5" width="14" height="9" rx="4.5" fill="none" stroke="#FFFFFF" stroke-width="2.2"/>',
            extra_pad=2,
        ),
        "power-bi.svg": make_badge(
            "Power BI",
            "#F2C811",
            "#111111",
            '<rect x="2" y="8.5" width="3" height="6" rx="0.8" fill="#111111" opacity="0.55"/>'
            '<rect x="6.5" y="5" width="3" height="9.5" rx="0.8" fill="#111111" opacity="0.78"/>'
            '<rect x="11" y="1.5" width="3" height="13" rx="0.8" fill="#111111"/>',
            extra_pad=2,
        ),
        "iis.svg": make_badge(
            "IIS",
            "#0078D4",
            "#FFFFFF",
            '<rect x="1.5" y="1.5" width="5.5" height="5.5" rx="0.6" fill="#FFFFFF"/>'
            '<rect x="8.8" y="1.5" width="5.5" height="5.5" rx="0.6" fill="#FFFFFF" opacity="0.88"/>'
            '<rect x="1.5" y="8.8" width="5.5" height="5.5" rx="0.6" fill="#FFFFFF" opacity="0.88"/>'
            '<rect x="8.8" y="8.8" width="5.5" height="5.5" rx="0.6" fill="#FFFFFF"/>',
            extra_pad=0,
        ),
        "anythingllm.svg": make_badge(
            "AnythingLLM",
            "#18181B",
            "#FFFFFF",
            '<path d="M2 12 L6.5 3.2 L11 12 M3.8 9.2 H9.2" fill="none" stroke="#10B981" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
            '<circle cx="13" cy="5" r="2" fill="#FFFFFF"/>',
            extra_pad=1,
        ),
        "qwen-3-5.svg": make_badge(
            "Qwen 3.5",
            "#4F46E5",
            "#FFFFFF",
            '<circle cx="7.5" cy="7.5" r="5" fill="none" stroke="#FFFFFF" stroke-width="1.8"/>'
            '<line x1="10.5" y1="10.5" x2="14" y2="14" stroke="#FFFFFF" stroke-width="1.9" stroke-linecap="round"/>'
            '<circle cx="7.5" cy="7.5" r="1.6" fill="#A5B4FC"/>',
            extra_pad=2,
        ),
        "rag.svg": make_badge(
            "RAG",
            "#059669",
            "#FFFFFF",
            '<circle cx="3" cy="4" r="2" fill="#FFFFFF"/>'
            '<circle cx="3" cy="12" r="2" fill="#FFFFFF"/>'
            '<circle cx="13" cy="8" r="2.2" fill="#FFFFFF"/>'
            '<line x1="4.8" y1="4.8" x2="11" y2="7.3" stroke="#FFFFFF" stroke-width="1.3"/>'
            '<line x1="4.8" y1="11.2" x2="11" y2="8.7" stroke="#FFFFFF" stroke-width="1.3"/>',
            extra_pad=0,
        ),
        "pose-estimation.svg": make_badge(
            "Pose Estimation",
            "#0D9488",
            "#FFFFFF",
            '<circle cx="8" cy="2.6" r="1.9" fill="#FFFFFF"/>'
            '<line x1="8" y1="4.5" x2="8" y2="9.6" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>'
            '<line x1="3" y1="6.4" x2="13" y2="6.4" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>'
            '<line x1="8" y1="9.6" x2="4.4" y2="14.2" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>'
            '<line x1="8" y1="9.6" x2="11.6" y2="14.2" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>',
            extra_pad=1,
        ),
        "arabic-rtl.svg": make_badge(
            "Arabic / RTL",
            "#18181B",
            "#FFFFFF",
            '<line x1="14" y1="5" x2="3.5" y2="5" stroke="#10B981" stroke-width="1.8" stroke-linecap="round"/>'
            '<path d="M6.5 2.4 L3.2 5 L6.5 7.6" fill="none" stroke="#10B981" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
            '<line x1="14" y1="11" x2="7" y2="11" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round" opacity="0.85"/>',
            extra_pad=2,
        ),
    }


def validate_xml(path: Path) -> None:
    tree = ET.parse(path)
    root = tree.getroot()
    if not root.tag.endswith("svg"):
        raise ValueError(f"{path.name}: root tag is not <svg>")


def build_preview_html(card_files: list[str], badge_files: list[str]) -> str:
    studied = ["card-kfupm.svg", "card-sdaia-kaust.svg", "card-aws.svg"]
    worked = ["card-amana.svg", "card-smartmind.svg", "card-moueen.svg", "card-tawseel.svg"]

    def render_card_row(files: list[str], label: str) -> str:
        imgs = "\n".join(
            f'          <div class="card-wrap"><img src="./assets/logos/{f}" alt="{f}" />'
            f'<span>{f}</span></div>'
            for f in files
        )
        return (
            f'        <div class="group">\n'
            f'          <h3>{label}</h3>\n'
            f'          <div class="row">\n{imgs}\n          </div>\n'
            f'        </div>'
        )

    def render_badge_row() -> str:
        custom = "\n".join(
            f'            <img src="./assets/badges/{f}" height="26" alt="{f}" />'
            for f in badge_files
        )
        sample_shields = "\n".join(
            [
                '            <img src="https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white" height="26" alt="Python" />',
                '            <img src="https://img.shields.io/badge/TensorFlow-FF6F00?style=flat&logo=tensorflow&logoColor=white" height="26" alt="TensorFlow" />',
                '            <img src="https://img.shields.io/badge/Next.js-09090B?style=flat&logo=nextdotjs&logoColor=white" height="26" alt="Next.js" />',
                '            <img src="https://img.shields.io/badge/Google_Cloud-4285F4?style=flat&logo=googlecloud&logoColor=white" height="26" alt="Google Cloud" />',
            ]
        )
        return (
            f'        <div class="group">\n'
            f'          <h3>Bespoke Micro-Badges (assets/badges/) vs Shields.io (height="26")</h3>\n'
            f'          <div class="badge-row">\n{custom}\n{sample_shields}\n          </div>\n'
            f'        </div>'
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Logo Cards &amp; Micro-Badges Preview — Dark / Light GitHub Canvas</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #18181b;
      color: #fafafa;
    }}
    .split {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 0;
    }}
    @media (min-width: 1200px) {{
      .split {{
        grid-template-columns: 1fr 1fr;
      }}
    }}
    .panel {{
      padding: 36px 28px;
      display: flex;
      flex-direction: column;
      gap: 28px;
    }}
    .dark {{
      background: #0d1117;
      color: #e6edf3;
      border-bottom: 1px solid #30363d;
    }}
    .light {{
      background: #ffffff;
      color: #1f2328;
    }}
    @media (min-width: 1200px) {{
      .dark {{ border-bottom: 0; border-right: 1px solid #30363d; }}
    }}
    .panel-header {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding-bottom: 12px;
      border-bottom: 1px solid currentColor;
      opacity: 0.9;
    }}
    .panel-header h2 {{
      font-family: "JetBrains Mono", ui-monospace, monospace;
      font-size: 13px;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }}
    .group h3 {{
      font-size: 13px;
      font-weight: 600;
      margin-bottom: 12px;
      opacity: 0.85;
    }}
    .row {{
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      align-items: center;
    }}
    .card-wrap {{
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
    }}
    .card-wrap img {{
      display: block;
      height: 84px;
      width: auto;
    }}
    .card-wrap span {{
      font-family: "JetBrains Mono", ui-monospace, monospace;
      font-size: 10px;
      opacity: 0.55;
    }}
    .badge-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }}
    .badge-row img {{
      display: block;
      height: 26px;
      width: auto;
    }}
  </style>
</head>
<body>
  <div class="split">
    <section class="panel dark">
      <div class="panel-header">
        <h2>GitHub Dark Mode (#0D1117)</h2>
        <span>{len(card_files)} cards · {len(badge_files)} custom badges</span>
      </div>
{render_card_row(studied, "Studied & Certified at")}
{render_card_row(worked, "Worked at")}
{render_badge_row()}
    </section>

    <section class="panel light">
      <div class="panel-header">
        <h2>GitHub Light Mode (#FFFFFF)</h2>
        <span>{len(card_files)} cards · {len(badge_files)} custom badges</span>
      </div>
{render_card_row(studied, "Studied & Certified at")}
{render_card_row(worked, "Worked at")}
{render_badge_row()}
    </section>
  </div>
</body>
</html>
"""


def main() -> None:
    OUT_LOGOS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_BADGES_DIR.mkdir(parents=True, exist_ok=True)

    cards = {
        "card-kfupm.svg": build_kfupm(),
        "card-sdaia-kaust.svg": build_sdaia_kaust(),
        "card-aws.svg": build_aws(),
        "card-amana.svg": build_amana(),
        "card-smartmind.svg": build_smartmind(),
        "card-moueen.svg": build_moueen(),
        "card-tawseel.svg": build_tawseel(),
    }

    for name, svg in cards.items():
        out = OUT_LOGOS_DIR / name
        out.write_text(svg, encoding="utf-8")
        validate_xml(out)
        print(f"CARD OK: {out.relative_to(REPO_ROOT)} ({len(svg)} bytes)")

    # Mirror logo cards to portfolio public/logos/ if that repo exists
    if PORTFOLIO_PUBLIC_LOGOS.parent.exists():
        PORTFOLIO_PUBLIC_LOGOS.mkdir(parents=True, exist_ok=True)
        for name in cards:
            shutil.copy2(OUT_LOGOS_DIR / name, PORTFOLIO_PUBLIC_LOGOS / name)
        print(f"MIRRORED {len(cards)} cards -> {PORTFOLIO_PUBLIC_LOGOS}")

    badges = build_badges()
    for name, svg in badges.items():
        out = OUT_BADGES_DIR / name
        out.write_text(svg, encoding="utf-8")
        validate_xml(out)
        print(f"BADGE OK: {out.relative_to(REPO_ROOT)} ({len(svg)} bytes)")

    preview = build_preview_html(list(cards.keys()), list(badges.keys()))
    PREVIEW_HTML.write_text(preview, encoding="utf-8")
    print(f"PREVIEW OK: {PREVIEW_HTML.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
