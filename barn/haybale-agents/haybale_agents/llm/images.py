"""An image for an LLM: a picture from the graph, encoded once as the request carries it.

Every API the nodes call takes an image as base64 data in a known format: a server as an
``image_url`` part with a ``data:`` URL, an agent program as an ACP image block. JPEG is
the one format every one of them takes, so the node sends JPEG: quality
:data:`JPEG_QUALITY`, its longest side shrunk to the node's *Max image size*. A model
shrinks a larger picture itself, so more pixels cost upload and time, not quality.
"""

from __future__ import annotations

import base64
import hashlib
import io
from dataclasses import dataclass
from typing import Any

JPEG_QUALITY = 85

MIME = "image/jpeg"


@dataclass(frozen=True)
class EncodedImage:
    """An image as a request carries it."""

    data: str
    """The JPEG, base64."""
    width: int
    height: int
    mime_type: str = MIME

    @property
    def data_url(self) -> str:
        """The ``data:`` URL a server's ``image_url`` part takes."""
        return f"data:{self.mime_type};base64,{self.data}"

    @property
    def digest(self) -> str:
        """A hash of the encoded image: part of a node's cache key."""
        return hashlib.sha256(self.data.encode("ascii")).hexdigest()


def encode_image(value: Any, max_size: int | None = None) -> EncodedImage | None:
    """Return ``value`` (an ``ImageValue``) as JPEG, its longest side at most ``max_size`` pixels.

    ``None`` or ``0`` for ``max_size`` keeps the size. Transparency is laid on white; a
    gray image stays gray. Returns ``None`` for no image or an empty one: the request
    then carries text only.
    """
    if value is None or getattr(value, "is_empty", True):
        return None
    from haybale_image.helpers import to_pil
    from PIL import Image

    picture = to_pil(value)
    if picture.mode == "RGBA":
        flat = Image.new("RGB", picture.size, (255, 255, 255))
        flat.paste(picture, mask=picture.getchannel("A"))
        picture = flat
    elif picture.mode not in ("RGB", "L"):
        picture = picture.convert("RGB")
    if max_size and max(picture.size) > max_size:
        picture.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    data = base64.b64encode(buffer.getvalue()).decode("ascii")
    return EncodedImage(data, picture.width, picture.height)
