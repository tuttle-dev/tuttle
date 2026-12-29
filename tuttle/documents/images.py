"""The user's logo and signature, prepared for documents."""

import base64
import io

import numpy
import PIL.Image

#: Logos are downscaled so the longest edge is at most this many pixels before
#: being stored as a base64 data URI in the per-user database.
LOGO_MAX_DIMENSION = 600

#: Signatures are stored at higher resolution for crisp 300 DPI print at ~5 cm.
SIGNATURE_MAX_DIMENSION = 1200


def normalize_logo(data_uri: str) -> str:
    """Validate, downscale, and re-encode a logo image as a PNG data URI.

    Accepts a ``data:image/...;base64,<...>`` string (or a bare base64 string),
    decodes it via PIL, scales the longest edge down to ``LOGO_MAX_DIMENSION``
    (never up), and returns a ``data:image/png;base64,<...>`` string. Raises on
    anything that is not a decodable image.
    """
    encoded = data_uri.split(",", 1)[1] if data_uri.startswith("data:") else data_uri
    raw = base64.b64decode(encoded)

    with PIL.Image.open(io.BytesIO(raw)) as img:
        img = img.convert("RGBA")
        # thumbnail() preserves aspect ratio and is a no-op when already smaller.
        img.thumbnail((LOGO_MAX_DIMENSION, LOGO_MAX_DIMENSION), PIL.Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")

    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def normalize_signature(data_uri: str) -> str:
    """Process a signature image: remove background, crop, and encode as PNG data URI.

    Accepts a photo or scan of a hand-written signature on paper. Automatically
    removes the paper background via soft alpha masking, darkens the ink, crops
    to the bounding box of the signature strokes, and returns a high-resolution
    transparent PNG suitable for embedding in documents.
    """
    encoded = data_uri.split(",", 1)[1] if data_uri.startswith("data:") else data_uri
    raw = base64.b64decode(encoded)

    with PIL.Image.open(io.BytesIO(raw)) as img:
        img = img.convert("RGBA")
        arr = numpy.array(img, dtype=numpy.float32)

    # Background detection: sample 10px-deep strips from all four corners
    h, w = arr.shape[:2]
    margin = min(10, h // 4, w // 4)
    corners = numpy.concatenate(
        [
            arr[:margin, :margin, :3].reshape(-1, 3),
            arr[:margin, -margin:, :3].reshape(-1, 3),
            arr[-margin:, :margin, :3].reshape(-1, 3),
            arr[-margin:, -margin:, :3].reshape(-1, 3),
        ]
    )
    bg_color = numpy.median(corners, axis=0)

    # Per-pixel color distance from background
    rgb = arr[:, :, :3]
    dist = numpy.sqrt(numpy.sum((rgb - bg_color) ** 2, axis=2))

    # Soft alpha: smooth falloff between thresholds
    low_thresh = 25.0
    high_thresh = 80.0
    alpha = numpy.clip((dist - low_thresh) / (high_thresh - low_thresh), 0.0, 1.0)

    # Darken ink toward black for consistent rendering regardless of lighting
    ink_alpha_mask = alpha > 0.1
    if ink_alpha_mask.any():
        for c in range(3):
            channel = arr[:, :, c]
            channel[ink_alpha_mask] = channel[ink_alpha_mask] * 0.2
            arr[:, :, c] = channel

    arr[:, :, 3] = alpha * 255.0

    # Crop to bounding box of non-transparent pixels
    opaque_mask = alpha > 0.01
    rows = numpy.any(opaque_mask, axis=1)
    cols = numpy.any(opaque_mask, axis=0)
    if rows.any() and cols.any():
        rmin, rmax = numpy.where(rows)[0][[0, -1]]
        cmin, cmax = numpy.where(cols)[0][[0, -1]]
        arr = arr[rmin : rmax + 1, cmin : cmax + 1]

    result = PIL.Image.fromarray(arr.astype(numpy.uint8), "RGBA")
    result.thumbnail((SIGNATURE_MAX_DIMENSION, SIGNATURE_MAX_DIMENSION), PIL.Image.LANCZOS)
    buf = io.BytesIO()
    result.save(buf, format="PNG")

    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
