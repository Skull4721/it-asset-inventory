"""QR codes for printable asset labels (SVG, so no image library is needed)."""

from __future__ import annotations

from urllib.parse import quote

import qrcode
import qrcode.image.svg
from qrcode.constants import ERROR_CORRECT_M


def asset_url(base_url: str, tag: str) -> str:
    return f"{base_url.rstrip('/')}/assets/{quote(tag, safe='')}"


def qr_svg(data: str) -> str:
    """Return an inline <svg> element. Medium error correction survives scuffed labels."""
    qr = qrcode.QRCode(
        error_correction=ERROR_CORRECT_M,
        box_size=10,
        border=2,
        image_factory=qrcode.image.svg.SvgPathImage,
    )
    qr.add_data(data)
    qr.make(fit=True)
    svg = qr.make_image().to_string(encoding="unicode")
    # Drop the XML declaration so the markup can be embedded inline in HTML.
    if svg.startswith("<?xml"):
        svg = svg[svg.index("?>") + 2 :].lstrip()
    return svg
