import io
import re
from urllib.parse import parse_qs, unquote_plus, urlparse

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
import zxingcpp

from app.config.settings import Settings
from app.models.investigation import ParsedUpiClaim

VPA_REGEX = re.compile(r"^[a-zA-Z0-9._-]{2,64}@[a-zA-Z0-9]{2,32}$")


class QrExtractionError(ValueError):
    """Raised when uploaded QR image or UPI URI fails validation or decoding."""


def _validate_and_load_image(image_bytes: bytes, settings: Settings) -> np.ndarray:
    if not image_bytes:
        raise QrExtractionError("Uploaded image file is empty.")
    if len(image_bytes) > settings.max_upload_bytes:
        raise QrExtractionError(
            f"Uploaded file exceeds maximum allowed size ({settings.max_upload_bytes} bytes)."
        )

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(image_bytes)) as img:
            if img.format not in {"PNG", "JPEG", "WEBP", "BMP"}:
                raise QrExtractionError(f"Unsupported image format: {img.format}")
            img = ImageOps.exif_transpose(img).convert("RGB")
            width, height = img.size
            if width > settings.max_image_dimension or height > settings.max_image_dimension:
                raise QrExtractionError(
                    f"Image dimensions ({width}x{height}) exceed max {settings.max_image_dimension}px."
                )
            return np.array(img)
    except UnidentifiedImageError as exc:
        raise QrExtractionError("Invalid or corrupted image file.") from exc


def decode_qr_bytes(image_bytes: bytes, settings: Settings) -> str:
    """Decode a QR payload from raw image bytes using zxing-cpp with OpenCV fallback."""
    rgb = _validate_and_load_image(image_bytes, settings)

    # Primary: zxing-cpp handles rotated, inverted, and noisy UPI QRs well
    results = zxingcpp.read_barcodes(rgb)
    for res in results:
        if res.text and res.text.strip():
            return res.text.strip()

    # Secondary: OpenCV QRCodeDetector on grayscale + slight contrast enhancement
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    detector = cv2.QRCodeDetector()
    data, _, _ = detector.detectAndDecode(bgr)
    if data and data.strip():
        return data.strip()

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    data_gray, _, _ = detector.detectAndDecode(gray)
    if data_gray and data_gray.strip():
        return data_gray.strip()

    raise QrExtractionError("No readable QR code detected in the uploaded image.")


def validate_campaign_url(url: str | None) -> str | None:
    """Validate optional user-supplied campaign URL without treating it as verified evidence."""
    if not url or not url.strip():
        return None
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or "." not in parsed.hostname:
        raise QrExtractionError("Supplied campaign URL is not a valid HTTP/HTTPS web URL.")
    return cleaned


def parse_upi_uri(
    raw_uri: str,
    input_type: str = "upi_uri",
    supplied_campaign_url: str | None = None,
    user_observed_screen_text: str | None = None,
) -> ParsedUpiClaim:
    """Deterministically parse a UPI payment URI into an unverified claim object."""
    uri = raw_uri.strip()
    parsed = urlparse(uri)
    if parsed.scheme.lower() != "upi" or parsed.netloc.lower() != "pay":
        raise QrExtractionError("QR/URI is not a valid upi://pay payment link.")

    params = parse_qs(parsed.query, keep_blank_values=False)

    def _first(key: str) -> str | None:
        vals = params.get(key)
        if not vals:
            return None
        val = unquote_plus(vals[0]).strip()
        return val or None

    pa = _first("pa")
    if not pa:
        raise QrExtractionError("UPI URI does not contain a payee VPA ('pa' parameter).")

    pa_clean = pa.lower()
    warnings: list[str] = []
    if not VPA_REGEX.match(pa_clean):
        raise QrExtractionError(f"Extracted VPA '{pa}' does not match standard UPI handle syntax.")

    pn = _first("pn")
    if not pn:
        warnings.append("QR URI omits 'pn' (claimed payee name).")

    validated_url = validate_campaign_url(supplied_campaign_url)
    screen_text = user_observed_screen_text.strip() if user_observed_screen_text else None
    if screen_text == "":
        screen_text = None

    return ParsedUpiClaim(
        input_type="qr_image" if input_type == "qr_image" else "upi_uri",
        raw_uri=uri,
        pa=pa_clean,
        pn=pn,
        mc=_first("mc"),
        am=_first("am"),
        tn=_first("tn"),
        supplied_campaign_url=validated_url,
        user_observed_screen_text=screen_text,
        parse_warnings=warnings,
    )
