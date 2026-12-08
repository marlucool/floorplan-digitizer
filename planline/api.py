"""Local API for Planline's floor-plan detection and association review.

The bundled YOLO model detects candidate regions. A geometric ranking stage
proposes value-to-line and line-to-wall-span hypotheses for human review; it
does not read dimensions or create measured geometry. The application does not intentionally persist source drawings
automatically; users can explicitly save portable project files. Multipart parsing may spool uploads to temporary storage.
"""
from __future__ import annotations

import base64
import importlib.util
import hmac
import ipaddress
import io
import mimetypes
import math
import sys
import tempfile
import warnings
from functools import lru_cache
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from urllib.parse import urlsplit

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

try:
    from ezdxf.addons import odafc
except ImportError:  # The optional converter is absent in lightweight test/runtime installs.
    odafc = None

from . import __version__, updater

from .association import associate_dimensions
from .constraints import DimensionChainRequest, validate_dimension_chain
from .constraint_solver import DimensionConstraintGraphRequest, solve_dimension_constraints
from .dxf_export import ManualGeometryDXFRequest, export_manual_geometry_dxf
from .dimensions import interpret_dimension_text
from .detection import detect_regions
from .dimension_constraints import WallDimensionCheckRequest, compare_wall_dimension
from .architecture import render_architecture_page
from .documentation import (
    discover_documents,
    render_documentation_index,
    render_document_page,
    safe_document_path,
)
from .ocr_studio_api import router as ocr_studio_router
from .reconstruction import WallReconstructionRequest, reconstruct_wall_edges

ROOT_DIR = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT_DIR / "web"
DETECTOR_PATH = ROOT_DIR / "yolo_floorplan.pt"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".pdf"}

app = FastAPI(
    title="Planline API",
    version=__version__,
    description="Local API for floor-plan region detection and review.",
)
_model_lock = Lock()

# The desktop service is loopback-only. In desktop mode, mutating requests also
# require a random per-launch HttpOnly/SameSite session cookie. The ASGI guard
# validates Host/Origin/Fetch Metadata and caps streamed bodies before multipart
# parsing can spool individual file parts.
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_DEFAULT_REQUEST_BODY_LIMIT = 16 * 1024 * 1024
_MULTIPART_BODY_OVERHEAD_BYTES = 2 * 1024 * 1024
_MAX_OCR_ARCHIVE_UPLOAD_BYTES = 100 * 1024 * 1024


class LocalApiRequestGuardMiddleware:
    """Validate the local browser boundary and cap streamed request bodies."""

    def __init__(self, app: Any) -> None:
        self.app = app

    @staticmethod
    def _reject(send: Any, status: int, detail: str) -> Any:
        async def response() -> None:
            body = detail.encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            })
            await send({"type": "http.response.body", "body": body, "more_body": False})
        return response()

    @staticmethod
    def _request_rejection(
        scope: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[int, str] | None:
        """Return a rejection reason for a request outside the local app boundary."""
        server = scope.get("server") or ("", 0)
        host_header = headers.get("host") or str(server[0])
        try:
            parsed_host = urlsplit("//" + host_header)
            host = (parsed_host.hostname or "").lower().rstrip(".")
            _ = parsed_host.port
        except ValueError:
            return 400, "Invalid Host header for the local Planline API."

        client = scope.get("client") or ("", 0)
        client_host = str(client[0]).lower()
        try:
            client_is_loopback = ipaddress.ip_address(client_host).is_loopback
        except ValueError:
            # Starlette's ASGI test transport uses this reserved synthetic peer
            # together with the reserved synthetic Host.
            client_is_loopback = client_host == "testclient" and host == "testserver"
        if not client_is_loopback:
            return 403, "The Planline API accepts connections only from this computer."

        test_client = host == "testserver" and client_is_loopback
        if (
            not host_header
            or (host not in _LOOPBACK_HOSTS and not test_client)
            or parsed_host.path
            or parsed_host.query
            or parsed_host.fragment
            or parsed_host.username is not None
            or parsed_host.password is not None
        ):
            return 400, "Invalid Host header for the local Planline API."

        origin = headers.get("origin")
        if origin:
            try:
                parsed_origin = urlsplit(origin)
                origin_host = (parsed_origin.hostname or "").lower().rstrip(".")
                _ = parsed_origin.port
            except ValueError:
                parsed_origin = None
                origin_host = ""

            origin_allowed_host = origin_host in _LOOPBACK_HOSTS or (
                test_client and origin_host == "testserver"
            )
            if (
                parsed_origin is None
                or not origin_allowed_host
                or parsed_origin.scheme != scope.get("scheme", "http")
                or parsed_origin.netloc.casefold() != host_header.casefold()
                or parsed_origin.username is not None
                or parsed_origin.password is not None
                or parsed_origin.path not in {"", "/"}
                or parsed_origin.query
                or parsed_origin.fragment
            ):
                return 403, "Cross-origin requests are not allowed by the local Planline API."

        method = str(scope.get("method", "GET")).upper()
        if method in {"POST", "PUT", "PATCH", "DELETE"} and not origin and not test_client:
            return 403, "State-changing requests must include a same-origin Origin header."

        fetch_site = headers.get("sec-fetch-site", "").casefold()
        if fetch_site and fetch_site not in {"same-origin", "none"}:
            return 403, "Cross-site browser requests are not allowed by the local Planline API."
        return None

    @staticmethod
    def _session_rejection(
        method: str,
        headers: dict[str, str],
        token: str | None,
    ) -> tuple[int, str] | None:
        """Require the per-launch HttpOnly session cookie for API mutations."""
        if not token or method.upper() not in {"POST", "PUT", "PATCH", "DELETE"}:
            return None
        raw_cookie = headers.get("cookie", "")
        if raw_cookie.count("planline_local_session=") != 1:
            return 403, "The local Planline session is missing or invalid."
        cookies = SimpleCookie()
        try:
            cookies.load(raw_cookie)
        except CookieError:
            return 403, "The local Planline session is missing or invalid."
        session_cookie = cookies.get("planline_local_session")
        if session_cookie is None or not hmac.compare_digest(session_cookie.value, token):
            return 403, "The local Planline session is missing or invalid."
        return None

    @staticmethod
    def _body_limit(method: str, path: str) -> int:
        if method not in {"POST", "PUT", "PATCH"}:
            return _DEFAULT_REQUEST_BODY_LIMIT
        if path == "/api/analyze" or path.endswith("/import-review") or path.endswith("/samples"):
            return MAX_UPLOAD_BYTES + _MULTIPART_BODY_OVERHEAD_BYTES
        if path.endswith("/import-archive"):
            return _MAX_OCR_ARCHIVE_UPLOAD_BYTES + _MULTIPART_BODY_OVERHEAD_BYTES
        return _DEFAULT_REQUEST_BODY_LIMIT

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        raw_headers: dict[str, str] = {}
        security_sensitive_headers = {"host", "origin", "content-length", "sec-fetch-site", "cookie"}
        for raw_name, raw_value in scope.get("headers", []):
            name = raw_name.decode("latin-1").lower()
            if name in security_sensitive_headers and name in raw_headers:
                await self._reject(send, 400, f"Duplicate {name} header.")
                return
            raw_headers[name] = raw_value.decode("latin-1")

        method = scope.get("method", "GET").upper()
        rejection = self._request_rejection(scope, raw_headers)
        if rejection is not None:
            await self._reject(send, *rejection)
            return

        application = scope.get("app")
        app_state = getattr(application, "state", None)
        session_token = getattr(app_state, "local_api_token", None)
        if not isinstance(session_token, str) or not session_token:
            session_token = None
        rejection = self._session_rejection(method, raw_headers, session_token)
        if rejection is not None:
            await self._reject(send, *rejection)
            return

        body_limit = self._body_limit(method, scope.get("path", ""))
        content_length = raw_headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError:
                await self._reject(send, 400, "Invalid Content-Length header.")
                return
            if declared_length < 0:
                await self._reject(send, 400, "Invalid Content-Length header.")
                return
            if declared_length > body_limit:
                await self._reject(send, 413, "Request body exceeds the local Planline API limit.")
                return

        # Buffer to a bounded spooled file, not an unbounded multipart upload.
        # The parser may spool individual parts later, but only after the whole
        # request has passed this aggregate body limit.
        body_store = tempfile.SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
        body_size = 0
        try:
            message_count = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                if message["type"] != "http.request":
                    continue
                chunk = message.get("body", b"")
                body_size += len(chunk)
                message_count += 1
                if body_size > body_limit or message_count > 100_000:
                    await self._reject(send, 413, "Request body exceeds the local Planline API limit.")
                    return
                body_store.write(chunk)
                if not message.get("more_body", False):
                    break

            body_store.seek(0)
            empty_body_pending = body_size == 0

            async def replay_receive() -> dict[str, Any]:
                nonlocal empty_body_pending
                if empty_body_pending:
                    empty_body_pending = False
                    return {"type": "http.request", "body": b"", "more_body": False}
                chunk = body_store.read(64 * 1024)
                if chunk:
                    position = body_store.tell()
                    body_store.seek(0, 2)
                    more_body = position < body_store.tell()
                    body_store.seek(position)
                    return {"type": "http.request", "body": chunk, "more_body": more_body}
                return await receive()

            response_send = send
            if session_token and method == "GET" and scope.get("path") in {"/", "/index.html"}:
                async def set_session_cookie(message: dict[str, Any]) -> None:
                    if message.get("type") == "http.response.start":
                        headers = list(message.get("headers", []))
                        cookie = (
                            "planline_local_session=" + session_token +
                            "; Path=/; HttpOnly; SameSite=Strict"
                        ).encode("ascii")
                        headers.append((b"set-cookie", cookie))
                        headers.append((b"cache-control", b"no-store"))
                        message = {**message, "headers": headers}
                    await send(message)
                response_send = set_session_cookie

            await self.app(scope, replay_receive, response_send)
        finally:
            body_store.close()


app.add_middleware(LocalApiRequestGuardMiddleware)


@lru_cache(maxsize=1)
def get_detector() -> Any:
    """Load the repository detector once, on the first analysis request."""
    if not DETECTOR_PATH.is_file():
        raise FileNotFoundError(
            f"Detector weights not found: {DETECTOR_PATH.name}. "
            "Restore the tracked model file before analysing."
        )
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            "Ultralytics is unavailable. Install the project requirements."
        ) from exc
    return YOLO(str(DETECTOR_PATH))


def _check_dimensions(width: int, height: int) -> None:
    if height <= 0 or width <= 0:
        raise ValueError("The drawing has invalid image dimensions.")
    if height * width > MAX_IMAGE_PIXELS:
        raise OverflowError(
            f"Image is {width} × {height}px; the limit is "
            f"{MAX_IMAGE_PIXELS:,} pixels."
        )


def _check_image_size(image: np.ndarray) -> None:
    height, width = image.shape[:2]
    _check_dimensions(width, height)


def apply_image_adjustments(
    image: np.ndarray,
    brightness: float = 0.0,
    contrast: float = 1.0,
) -> np.ndarray:
    """Adjust pixel intensity without changing image dimensions or coordinates."""
    if not math.isfinite(brightness) or not -100.0 <= brightness <= 100.0:
        raise ValueError("Brightness must be between -100 and 100.")
    if not math.isfinite(contrast) or not 0.5 <= contrast <= 2.0:
        raise ValueError("Contrast must be between 0.5 and 2.0.")
    return np.clip(
        image.astype(np.float32) * float(contrast) + float(brightness),
        0,
        255,
    ).astype(np.uint8)


def _decode_raster(data: bytes) -> np.ndarray:
    # Read dimensions from the image header before OpenCV allocates the full
    # decoded raster. The application limit is lower than Pillow's default
    # decompression-bomb threshold, so enforce our own limit here.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                width, height = probe.size
                _check_dimensions(width, height)
    except OverflowError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise OverflowError("The uploaded image exceeds the pixel limit.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("The uploaded file is not a readable supported image.") from exc

    encoded = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("The uploaded file is not a readable supported image.")
    _check_image_size(image)
    return image


def decode_upload(data: bytes, filename: str, page_index: int = 0) -> tuple[np.ndarray, dict[str, Any]]:
    """Decode an image or rasterise the selected zero-based PDF page in memory."""
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError("Use PNG, JPG, WEBP, TIFF or PDF.")
    if not data:
        raise ValueError("The uploaded file is empty.")

    if suffix != ".pdf":
        if page_index != 0:
            raise ValueError("Page selection is only available for PDF files.")
        return _decode_raster(data), {
            "source_type": "image",
            "page_count": 1,
            "page_index": 0,
        }

    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PDF support requires PyMuPDF.") from exc

    try:
        document = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ValueError("The PDF is damaged, encrypted or unreadable.") from exc

    try:
        if document.is_encrypted:
            raise ValueError("Password-protected PDFs are not supported.")
        if document.page_count < 1:
            raise ValueError("The PDF contains no pages.")
        if page_index < 0 or page_index >= document.page_count:
            raise ValueError(
                f"Page {page_index + 1} is outside this PDF. "
                f"Choose a page from 1 to {document.page_count}."
            )

        page = document.load_page(page_index)
        rect = page.rect
        page_area = max(float(rect.width * rect.height), 1.0)
        scale = min(2.0, (MAX_IMAGE_PIXELS / page_area) ** 0.5)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        channels = pixmap.n
        raster = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
            pixmap.height, pixmap.width, channels
        )
        if channels == 4:
            image = cv2.cvtColor(raster, cv2.COLOR_RGBA2BGR)
        elif channels == 3:
            image = cv2.cvtColor(raster, cv2.COLOR_RGB2BGR)
        else:
            image = cv2.cvtColor(raster, cv2.COLOR_GRAY2BGR)
        _check_image_size(image)
        return image, {
            "source_type": "pdf",
            "page_count": document.page_count,
            "page_index": page_index,
        }
    finally:
        document.close()


def serialise_detections(result: Any, image_shape: tuple[int, ...]) -> list[dict[str, Any]]:
    """Convert an Ultralytics result into stable frontend records."""
    height, width = image_shape[:2]
    boxes = getattr(result, "boxes", None)
    if boxes is None:
        return []

    names = getattr(result, "names", {}) or {}
    detections: list[dict[str, Any]] = []
    for index in range(len(boxes)):
        coords = boxes.xyxy[index].tolist()
        class_id = int(boxes.cls[index].item())
        confidence = float(boxes.conf[index].item())
        x1, y1, x2, y2 = (float(value) for value in coords)
        if not all(math.isfinite(value) for value in (x1, y1, x2, y2, confidence)):
            continue
        x1, x2 = max(0.0, min(float(width), x1)), max(0.0, min(float(width), x2))
        y1, y2 = max(0.0, min(float(height), y1)), max(0.0, min(float(height), y2))
        if x2 <= x1 or y2 <= y1:
            continue
        if isinstance(names, dict):
            class_name = names.get(class_id, str(class_id))
        elif isinstance(names, (list, tuple)) and 0 <= class_id < len(names):
            class_name = names[class_id]
        else:
            class_name = str(class_id)
        detections.append({
            "id": f"det-{len(detections) + 1:03d}",
            "class_name": str(class_name),
            "confidence": round(max(0.0, min(1.0, confidence)), 4),
            "bbox": {
                "x1": round(x1, 2), "y1": round(y1, 2),
                "x2": round(x2, 2), "y2": round(y2, 2),
                "width": round(x2 - x1, 2), "height": round(y2 - y1, 2),
            },
            "centre": {
                "x": round((x1 + x2) / 2, 2),
                "y": round((y1 + y2) / 2, 2),
            },
        })
    return detections


MAX_DIMENSION_CROPS = 30


def make_region_crop(image: np.ndarray, bbox: dict[str, float]) -> dict[str, Any] | None:
    """Create a bounded, padded crop from the original-resolution source image."""
    height, width = image.shape[:2]
    pad_x = max(6, int(round(bbox["width"] * 0.15)))
    pad_y = max(6, int(round(bbox["height"] * 0.25)))
    x1 = max(0, int(math.floor(bbox["x1"])) - pad_x)
    y1 = max(0, int(math.floor(bbox["y1"])) - pad_y)
    x2 = min(width, int(math.ceil(bbox["x2"])) + pad_x)
    y2 = min(height, int(math.ceil(bbox["y2"])) + pad_y)
    if x2 <= x1 or y2 <= y1:
        return None
    crop = image[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    edge = max(crop.shape[:2])
    scale = min(4.0, 384.0 / edge) if edge < 384 else 384.0 / edge
    if abs(scale - 1.0) > 0.01:
        interpolation = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
        crop = cv2.resize(
            crop,
            (max(1, int(round(crop.shape[1] * scale))), max(1, int(round(crop.shape[0] * scale)))),
            interpolation=interpolation,
        )
    ok, encoded = cv2.imencode(".png", crop, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        return None
    return {
        "crop_bbox": {
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "width": x2 - x1, "height": y2 - y1,
        },
        "crop_data_url": "data:image/png;base64," + base64.b64encode(encoded).decode("ascii"),
    }


def make_preview_data_url(image: np.ndarray, max_edge: int = 1600) -> str:
    """Create a bounded JPEG preview for the browser without saving the upload."""
    height, width = image.shape[:2]
    scale = min(1.0, max_edge / max(height, width))
    if scale < 1.0:
        image = cv2.resize(
            image,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise RuntimeError("Could not generate a preview of the uploaded drawing.")
    return "data:image/jpeg;base64," + base64.b64encode(encoded.tobytes()).decode("ascii")


@app.get("/architecture", response_class=HTMLResponse)
def architecture_notes() -> HTMLResponse:
    """Render the maintained architecture notes inside the Planline UI."""
    notes_path = ROOT_DIR / "docs" / "PLANLINE_ARCHITECTURE.md"
    if not notes_path.is_file():
        raise HTTPException(status_code=404, detail="Architecture notes are not installed.")
    page = render_architecture_page(
        notes_path.read_text(encoding="utf-8"),
        asset_prefix="/",
        home_href="/",
        drawing_href="/drawing",
        ocr_href="/ocr",
        settings_href="/settings",
        architecture_href="/architecture",
    )
    return HTMLResponse(content=page)


@app.get("/documentation", response_class=HTMLResponse)
@app.get("/documentation/", response_class=HTMLResponse)
def documentation_home() -> HTMLResponse:
    """Show every discoverable document and reference file in docs/."""
    documents = discover_documents(ROOT_DIR / "docs")
    page = render_documentation_index(
        documents,
        home_href="/",
        drawing_href="/drawing",
        ocr_href="/ocr",
        settings_href="/settings",
        documentation_href="/documentation",
    )
    return HTMLResponse(content=page)


@app.get("/documentation/{doc_path:path}", response_class=HTMLResponse)
def documentation_file(doc_path: str) -> HTMLResponse:
    """Render Markdown, images, PDFs, source files and attachments from docs/."""
    try:
        source_path = safe_document_path(ROOT_DIR / "docs", doc_path)
    except (FileNotFoundError, OSError):
        raise HTTPException(status_code=404, detail="Documentation file not found.") from None

    documents = discover_documents(ROOT_DIR / "docs")
    relative_path = source_path.relative_to(ROOT_DIR / "docs").as_posix()
    document = next((item for item in documents if item["path"] == relative_path), None)
    if document is None:
        raise HTTPException(status_code=404, detail="Documentation file not found.")

    page = render_document_page(
        document,
        source_path.read_bytes() if document["kind"] in {"markdown", "source"} else b"",
        documents,
        static_site=False,
        current_output_path=f"documentation/{doc_path}",
        asset_prefix="/",
        home_href="/",
        drawing_href="/drawing",
        ocr_href="/ocr",
        settings_href="/settings",
        documentation_href="/documentation",
    )
    return HTMLResponse(content=page)


@app.get("/docs/{doc_path:path}", response_class=FileResponse)
def documentation_asset(doc_path: str) -> FileResponse:
    """Serve original documentation assets for images, PDFs and downloads."""
    try:
        source_path = safe_document_path(ROOT_DIR / "docs", doc_path)
    except (FileNotFoundError, OSError):
        raise HTTPException(status_code=404, detail="Documentation asset not found.") from None
    relative_path = source_path.relative_to(ROOT_DIR / "docs").as_posix()
    document = next(
        (item for item in discover_documents(ROOT_DIR / "docs") if item["path"] == relative_path),
        None,
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Documentation asset not found.")
    media_type = mimetypes.guess_type(source_path.name)[0] or "application/octet-stream"
    # Source files (including HTML) must download instead of executing in the
    # application's origin. Images and PDFs remain inline for the document viewer.
    filename = source_path.name if document["kind"] in {"source", "download"} else None
    return FileResponse(source_path, media_type=media_type, filename=filename)


@app.get("/api/health")
def health() -> dict[str, Any]:
    """Report readiness without loading model weights."""
    return {
        "status": "ok",
        "application": "Planline",
        "version": app.version,
        "detector_weights_present": DETECTOR_PATH.is_file(),
        "detector_loaded": get_detector.cache_info().currsize > 0,
        "ocr_available": (
            sys.version_info.major == 3
            and 11 <= sys.version_info.minor <= 13
            and importlib.util.find_spec("paddle") is not None
            and importlib.util.find_spec("paddleocr") is not None
        ),
        "dimension_chain_validation_available": True,
        "dimension_association_available": True,
        "manual_geometry_available": True,
        "automatic_geometry_available": False,
        "dimension_driven_wall_draft_available": True,
        "geometry_available": False,
    }


@app.get("/api/updates/check")
def check_for_updates() -> dict[str, Any]:
    """Check the latest stable Planline GitHub release without changing files."""
    try:
        return updater.check_for_updates()
    except updater.UpdateError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/updates/install")
def install_update() -> dict[str, str]:
    """Download, verify and hand off a stable Windows release update."""
    try:
        return updater.stage_and_launch_update()
    except updater.UpdateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/validate-wall-dimension")
def validate_wall_dimension_endpoint(request: WallDimensionCheckRequest) -> dict[str, Any]:
    """Compare a user-drawn wall to a manually verified explicit dimension."""
    return compare_wall_dimension(request)


class DimensionTextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=128)
    default_unit: Literal["mm", "cm", "m", "in", "ft"] | None = None


@app.post("/api/interpret-dimension")
def interpret_dimension_endpoint(request: DimensionTextRequest) -> dict[str, Any]:
    """Interpret explicitly written dimension syntax without assuming missing units."""
    return interpret_dimension_text(request.text, request.default_unit)


@app.post("/api/validate-dimension-chain")
def validate_dimension_chain_endpoint(
    request: DimensionChainRequest,
) -> dict[str, object]:
    """Check a manually supplied dimension chain; this route does not run OCR."""
    return validate_dimension_chain(request)


@app.post("/api/solve-dimension-constraints")
def solve_dimension_constraints_endpoint(
    request: DimensionConstraintGraphRequest,
) -> dict[str, Any]:
    """Solve a graph of explicitly reviewed dimensions without editing geometry."""
    return solve_dimension_constraints(request)


@app.post("/api/reconstruct-wall-draft")
def reconstruct_wall_draft_endpoint(request: WallReconstructionRequest) -> dict[str, Any]:
    """Build reviewable wall-face edges from verified dimensions and associations."""
    try:
        return reconstruct_wall_edges(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/export-dxf")
def export_manual_geometry_dxf_endpoint(
    request: ManualGeometryDXFRequest,
) -> Response:
    """Export editable walls, rooms, opening markers and reviewed dimension annotations on typed layers."""
    try:
        content = export_manual_geometry_dxf(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/dxf",
        headers={"Content-Disposition": 'attachment; filename="planline-manual-geometry.dxf"'},
    )


@app.get("/api/dwg-capability")
def dwg_capability() -> dict[str, Any]:
    """Report whether the optional ODA File Converter is available locally."""
    try:
        available = bool(odafc and odafc.is_installed())
    except Exception:
        available = False
    return {
        "available": available,
        "converter": "ODA File Converter",
        "target_version": "R2018",
        "message": (
            "DWG export is ready."
            if available
            else "Install ODA File Converter separately to enable native DWG export. DXF export remains available."
        ),
    }


@app.post("/api/export-dwg")
def export_manual_geometry_dwg_endpoint(
    request: ManualGeometryDXFRequest,
) -> Response:
    """Convert the same reviewed, layered DXF output to an R2018 DWG when ODA is installed."""
    try:
        converter_available = bool(odafc and odafc.is_installed())
    except Exception:
        converter_available = False
    if not converter_available:
        raise HTTPException(
            status_code=503,
            detail="ODA File Converter is not installed or could not be located. Export DXF instead or install the optional converter.",
        )
    try:
        dxf_content = export_manual_geometry_dxf(request)
        with tempfile.TemporaryDirectory(prefix="planline-dwg-") as temporary_directory:
            source_path = Path(temporary_directory) / "planline-export.dxf"
            target_path = Path(temporary_directory) / "planline-export.dwg"
            source_path.write_bytes(dxf_content)
            odafc.convert(
                source_path,
                target_path,
                version="R2018",
                audit=True,
                replace=True,
            )
            if not target_path.is_file() or target_path.stat().st_size == 0:
                raise RuntimeError("The DWG converter did not create a valid output file.")
            dwg_content = target_path.read_bytes()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except odafc.ODAFCNotInstalledError as exc:
        raise HTTPException(
            status_code=503,
            detail="ODA File Converter is not installed or could not be located.",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="DWG conversion failed. Check the ODA File Converter installation; the DXF export is still available.",
        ) from exc
    return Response(
        content=dwg_content,
        media_type="application/acad",
        headers={"Content-Disposition": 'attachment; filename="planline-reviewed-drawing.dwg"'},
    )


def _analyse_drawing_data(
    data: bytes,
    filename: str,
    page_index: int,
    confidence_threshold: float,
    brightness: float,
    contrast: float,
) -> dict[str, Any]:
    """Decode and analyse an upload in a worker thread, never on the ASGI loop."""
    try:
        image, source_info = decode_upload(data, filename, page_index=page_index)
    except OverflowError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    processed_image = apply_image_adjustments(image, brightness=brightness, contrast=contrast)

    try:
        # Serialize lazy model construction as well as inference. lru_cache
        # protects its cache bookkeeping, but concurrent first calls can still
        # execute the wrapped loader more than once.
        with _model_lock:
            detector = get_detector()
            detections, inference_info = detect_regions(
                detector,
                processed_image,
                confidence_threshold,
                serialise_detections,
            )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="The detector failed. Check the local server log.",
        ) from exc

    counts: dict[str, int] = {}
    for detection in detections:
        label = detection["class_name"]
        counts[label] = counts.get(label, 0) + 1

    dimension_candidates = [
        item for item in detections if item["class_name"] == "dimension_value"
    ]
    association_candidates = associate_dimensions(detections)
    association_by_value = {
        item["dimension_value_id"]: item for item in association_candidates
    }
    dimension_regions = []
    for index, item in enumerate(dimension_candidates):
        region = dict(item)
        region["association"] = association_by_value.get(
            item["id"],
            {"dimension_value_id": item["id"], "status": "unmatched", "candidate_lines": [], "confirmed": False},
        )
        if index < MAX_DIMENSION_CROPS:
            crop = make_region_crop(processed_image, item["bbox"])
            if crop is not None:
                region.update(crop)
        dimension_regions.append(region)
    height, width = processed_image.shape[:2]
    notes = [
        "Detected boxes are candidate regions, not recognised measurements.",
        "The API returns before OCR; the Drawing UI runs local OCR automatically when its inference runtime is available. Readings remain unverified.",
        "Geometric association candidates rank dimension-value boxes against dimension lines and wall pairs; they are unconfirmed hypotheses, not verified measurements.",
        "Association scores are relative geometric-fit rankings, not probabilities or measurement confidence.",
        "No pixel-to-millimetre scale has been inferred.",
        "DXF export includes only editable wall, room and opening geometry plus explicitly reviewed dimension annotations; raw detections and OCR suggestions are never exported.",
        "The bundled detector was trained on a small dataset of simplified plans; review all detections.",
    ]
    if inference_info["strategy"] == "overlapping_tiles":
        notes.append(
            f"Large drawing analysed in {inference_info['tile_count']} overlapping high-resolution tiles. "
            "Tile overlap duplicates were merged and all boxes were mapped back to original source pixels."
        )
    elif inference_info.get("fallback_reason") == "tile_limit_exceeded":
        notes.append(
            f"High-resolution tiling was skipped because {inference_info['estimated_tile_count']} tiles "
            "would exceed the configured safety limit; full-page detection was used instead."
        )
    if len(dimension_candidates) > MAX_DIMENSION_CROPS:
        notes.append(
            f"Only the first {MAX_DIMENSION_CROPS} dimension-value candidates include review crops."
        )
    if source_info.get("note"):
        notes.append(source_info["note"])

    return {
        "filename": Path(filename).name,
        "source": source_info,
        "image": {"width": width, "height": height},
        "preprocessing": {"brightness": brightness, "contrast": contrast, "method": "linear_intensity_only"},
        "preview_data_url": make_preview_data_url(processed_image),
        "counts": counts,
        "confidence_threshold": confidence_threshold,
        "inference": inference_info,
        "detections": detections,
        "dimension_regions": dimension_regions,
        "association_candidates": association_candidates,
        "notes": notes,
        "export_ready": False,
    }

@app.post("/api/analyze")
async def analyze_drawing(
    file: UploadFile = File(...),
    confidence_threshold: float = Form(0.25),
    page_index: int = Form(0),
    brightness: float = Form(0.0),
    contrast: float = Form(1.0),
) -> dict[str, Any]:
    """Detect candidate regions after multipart parsing and bounded in-memory decoding."""
    if not math.isfinite(confidence_threshold) or not 0.0 < confidence_threshold <= 1.0:
        raise HTTPException(
            status_code=422,
            detail="confidence_threshold must be greater than 0 and at most 1.",
        )
    if not math.isfinite(brightness) or not -100.0 <= brightness <= 100.0:
        raise HTTPException(status_code=422, detail="brightness must be between -100 and 100.")
    if not math.isfinite(contrast) or not 0.5 <= contrast <= 2.0:
        raise HTTPException(status_code=422, detail="contrast must be between 0.5 and 2.0.")

    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="The upload has no filename.")
    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=415, detail="Use PNG, JPG, WEBP, TIFF or PDF.")

    if file.size is not None and file.size > MAX_UPLOAD_BYTES:
        await file.close()
        raise HTTPException(status_code=413, detail="Upload limit is 25 MB.")

    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Upload limit is 25 MB.")

    return await run_in_threadpool(
        _analyse_drawing_data,
        data,
        filename,
        page_index,
        confidence_threshold,
        brightness,
        contrast,
    )


@app.get("/")
def index() -> FileResponse:
    """Open the dashboard as the single application entry point."""
    return FileResponse(WEB_DIR / "dashboard.html")


@app.get("/dashboard", response_class=FileResponse)
def dashboard_page() -> FileResponse:
    """Serve the Planline workspace dashboard."""
    return FileResponse(WEB_DIR / "dashboard.html")

@app.get("/drawing", response_class=FileResponse)
def drawing_page() -> FileResponse:
    """Serve the drawing and geometry workspace."""
    return FileResponse(WEB_DIR / "index.html")


@app.get("/settings", response_class=FileResponse)
def settings_page() -> FileResponse:
    """Serve application settings and the in-app release updater."""
    return FileResponse(WEB_DIR / "settings.html")


@app.get("/ocr", response_class=FileResponse)
def ocr_studio() -> FileResponse:
    """Serve the local OCR annotation and training workbench."""
    return FileResponse(WEB_DIR / "ocr.html")


app.include_router(ocr_studio_router)

app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
