"""Curate verified, full-string dimension crops for Planline OCR experiments.

The dataset is kept separate from the source repository by default. Each sample
stores the exact transcription, crop image, source drawing group and optional
writer group. Splits keep identical and perceptually near-identical source/crop
images together to reduce train/test leakage from re-encoded or slightly shifted
copies.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import warnings
from collections import Counter
from pathlib import Path, PurePosixPath
from functools import lru_cache
from typing import Any

import cv2
import numpy as np
from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image, UnidentifiedImageError

DATASET_SCHEMA = "planline-handwriting-crops/v1"
REVIEW_SCHEMA = "planline-detection-review/v1"
MANIFEST_NAME = "manifest.jsonl"
SPLITS_NAME = "splits.json"
MAX_IMAGE_PIXELS = 25_000_000
MAX_IMAGE_BYTES = 25 * 1024 * 1024
VALID_STYLES = {"handwritten", "printed", "unclear", "unknown"}


# Dataset mutations are read-modify-write transactions. The API can call these
# helpers from both async handlers and FastAPI's worker pool, so serialise every
# transaction per dataset instead of relying on a shared fixed .tmp filename.
_DATASET_LOCKS: dict[str, Any] = {}
_DATASET_LOCKS_GUARD = threading.Lock()


def _dataset_mutation_lock(dataset_dir: Path) -> Any:
    key = os.fspath(dataset_dir.resolve())
    with _DATASET_LOCKS_GUARD:
        return _DATASET_LOCKS.setdefault(key, threading.RLock())


def _atomic_write_text(destination: Path, content: str) -> None:
    """Write UTF-8 text through a unique same-directory file and atomic replace."""
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=destination.parent,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _decode_raster(path: Path) -> np.ndarray:
    """Decode using the same OpenCV colour path as the web detector API."""
    if not path.is_file():
        raise ValueError(f"Image does not exist: {path}")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError(f"Image file is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB: {path.name}")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as probe:
                width, height = probe.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    raise ValueError(
                        f"Image dimensions {width} × {height} exceed the "
                        f"{MAX_IMAGE_PIXELS:,}-pixel dataset limit."
                    )
    except ValueError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ValueError("Image exceeds the configured pixel limit.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError(
            f"Could not read {path.name} as a raster image. For PDF input, "
            "rasterise the analysed page first."
        ) from exc

    encoded = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"OpenCV could not decode image: {path}")
    height, width = image.shape[:2]
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError("Decoded image exceeds the configured pixel limit.")
    return image


def _encode_png(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise ValueError("Could not encode crop as PNG.")
    return encoded.tobytes()


def _perceptual_hash(image: np.ndarray) -> str | None:
    """Return a compact DCT hash tolerant of lossless/JPEG encoding differences."""
    if image.ndim == 2:
        grayscale = image
    elif image.ndim == 3 and image.shape[2] == 3:
        grayscale = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        raise ValueError("Perceptual hashing requires a grayscale or BGR raster image.")
    # Uniform/near-empty crops have no useful perceptual identity. Treating
    # their identical low-frequency hashes as duplicates would collapse
    # unrelated samples and make their train/test split uninformative.
    if float(np.std(grayscale)) < 4.0:
        return None
    resized = cv2.resize(grayscale, (32, 32), interpolation=cv2.INTER_AREA)
    coefficients = cv2.dct(np.float32(resized))[:8, :8].reshape(-1)
    median = float(np.median(coefficients[1:]))
    value = 0
    for coefficient in coefficients:
        value = (value << 1) | int(float(coefficient) > median)
    return f"{value:016x}"


def _perceptual_hash_variants(image: np.ndarray) -> list[str]:
    """Hash a small translation neighbourhood to tolerate 1px crop-boundary shifts."""
    if image.ndim == 2:
        grayscale = image
    elif image.ndim == 3 and image.shape[2] == 3:
        grayscale = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        raise ValueError("Perceptual hashing requires a grayscale or BGR raster image.")

    # Decide whether a perceptual identity is meaningful on the original
    # crop. Translation padding must never make a blank/solid patch appear
    # textured and accidentally group unrelated samples.
    if float(np.std(grayscale)) < 4.0:
        return []

    height, width = grayscale.shape[:2]
    hashes = {
        digest
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if (
            digest := _perceptual_hash(
                cv2.warpAffine(
                    grayscale,
                    np.float32([[1, 0, dx], [0, 1, dy]]),
                    (width, height),
                    flags=cv2.INTER_NEAREST,
                    borderMode=cv2.BORDER_CONSTANT,
                    borderValue=255,
                )
            )
        ) is not None
    }
    return sorted(hashes)


def _union_near_hashes(
    records: list[tuple[str, str]],
    *,
    max_distance: int,
    union: Any,
) -> None:
    """Union sample keys whose 64-bit perceptual hashes are near in Hamming space."""
    if not records:
        return

    # A BK-tree keeps neighbour lookup practical as OCR datasets grow. Each
    # node stores all sample keys with the same 64-bit hash.
    def distance(left: int, right: int) -> int:
        return (left ^ right).bit_count()

    root: dict[str, Any] | None = None
    for digest, sample_key in records:
        value = int(digest, 16)
        if root is None:
            root = {"value": value, "keys": [sample_key], "children": {}}
            continue

        pending = [root]
        while pending:
            node = pending.pop()
            gap = distance(value, node["value"])
            if gap <= max_distance:
                for existing_key in node["keys"]:
                    union(sample_key, existing_key)
            lower = max(0, gap - max_distance)
            upper = gap + max_distance
            pending.extend(
                child
                for edge, child in node["children"].items()
                if lower <= edge <= upper
            )

        node = root
        while True:
            gap = distance(value, node["value"])
            if gap == 0:
                node["keys"].append(sample_key)
                break
            child = node["children"].get(gap)
            if child is None:
                node["children"][gap] = {
                    "value": value,
                    "keys": [sample_key],
                    "children": {},
                }
                break
            node = child


_WINDOWS_RESERVED_PATH_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
    *(f"COM{number}" for number in ("¹", "²", "³")),
    *(f"LPT{number}" for number in ("¹", "²", "³")),
}


def _dataset_image_path(dataset_dir: Path, image_rel: Any) -> Path:
    """Resolve a portable, relative crop path inside a dataset directory."""
    if not isinstance(image_rel, str) or not image_rel or "\\" in image_rel:
        raise ValueError("Sample has an invalid or non-portable image_path.")
    pure = PurePosixPath(image_rel)
    if pure.is_absolute() or not pure.parts or any(
        part in {"", ".", ".."}
        or ":" in part
        or part.endswith((".", " "))
        or any(ord(character) < 32 for character in part)
        or part.split(".", 1)[0].rstrip(" .").upper() in _WINDOWS_RESERVED_PATH_NAMES
        for part in pure.parts
    ):
        raise ValueError("Sample has an unsafe or non-portable image_path.")
    root = dataset_dir.resolve()
    image_path = (root / Path(*pure.parts)).resolve()
    if not image_path.is_relative_to(root):
        raise ValueError("Sample image path escapes the dataset directory.")
    return image_path


def _normalise_writer(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _crop_id(
    source_id: str,
    crop_sha256: str,
    text: str,
    writer_id: str | None,
    detection_id: str | None,
) -> str:
    identity = "\0".join((source_id, writer_id or "", detection_id or "", crop_sha256, text))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def _read_manifest_unlocked(dataset_dir: Path) -> list[dict[str, Any]]:
    manifest = dataset_dir / MANIFEST_NAME
    if not manifest.exists():
        return []
    entries: list[dict[str, Any]] = []
    with manifest.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {manifest.name} line {line_number}.") from exc
            if not isinstance(item, dict):
                raise ValueError(f"Manifest line {line_number} must be a JSON object.")
            entries.append(item)
    return entries


def _read_manifest(dataset_dir: Path) -> list[dict[str, Any]]:
    """Read the manifest under the same lock used by all dataset mutations."""
    with _dataset_mutation_lock(dataset_dir):
        return _read_manifest_unlocked(dataset_dir)


def _existing_crop_image_labels(
    dataset_dir: Path,
    entries: list[dict[str, Any]],
) -> dict[str, str]:
    """Validate stored image hashes and reject contradictory labels for identical pixels."""
    dataset_root = dataset_dir.resolve()
    labels_by_image: dict[str, str] = {}
    for item in entries:
        digest = item.get("crop_sha256")
        image_rel = item.get("image_path")
        image_path = _dataset_image_path(dataset_dir, image_rel)
        if not image_path.is_file():
            raise ValueError("Existing dataset contains a missing or unsafe crop image.")
        actual_digest = _sha256_file(image_path)
        if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
            if actual_digest != digest:
                raise ValueError(
                    f"Image checksum mismatch for existing sample {item.get('crop_id', 'unknown')}."
                )
        else:
            # Backward compatibility for v1 manifests written before crop hashes
            # were stored: derive the identity from the actual saved image.
            digest = actual_digest
        label = str(item.get("text", "")).strip()
        previous_label = labels_by_image.get(digest)
        if previous_label is not None and previous_label != label:
            raise ValueError(
                "Existing dataset contains identical crop images with conflicting transcriptions. "
                "Correct the labels before importing more samples."
            )
        labels_by_image[digest] = label
    return labels_by_image


def _write_entries(dataset_dir: Path, new_entries: list[tuple[dict[str, Any], bytes]]) -> dict[str, int]:
    with _dataset_mutation_lock(dataset_dir):
        dataset_dir.mkdir(parents=True, exist_ok=True)
        images_dir = dataset_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        existing = _read_manifest(dataset_dir)
        existing_by_id = {item.get("crop_id"): item for item in existing}
        if len(existing_by_id) != len(existing):
            raise ValueError("Existing manifest contains duplicate crop_id values; fix it before importing more crops.")

        # Identical pixels cannot legitimately carry two different transcriptions.
        # Check the complete import batch before writing any image files so a
        # contradictory label cannot partially modify the dataset.
        labels_by_image = _existing_crop_image_labels(dataset_dir, existing)
        for entry, _image_bytes in new_entries:
            digest = entry.get("crop_sha256")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                continue
            label = str(entry.get("text", "")).strip()
            previous_label = labels_by_image.get(digest)
            if previous_label is not None and previous_label != label:
                raise ValueError(
                    "Identical crop image already has a different transcription. "
                    "Correct the existing label or inspect the crop before importing it again."
                )
            labels_by_image[digest] = label

        added = 0
        skipped = 0
        for entry, image_bytes in new_entries:
            crop_id = entry["crop_id"]
            previous = existing_by_id.get(crop_id)
            if previous is not None:
                if previous.get("crop_sha256") != entry.get("crop_sha256") or previous.get("text") != entry.get("text"):
                    raise ValueError(f"Crop ID collision with different content: {crop_id}")
                skipped += 1
                continue
            image_path = dataset_dir / entry["image_path"]
            image_path.parent.mkdir(parents=True, exist_ok=True)
            image_path.write_bytes(image_bytes)
            existing.append(entry)
            existing_by_id[crop_id] = entry
            added += 1

        if added:
            manifest_path = dataset_dir / MANIFEST_NAME
            manifest_content = "".join(
                json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
                for item in existing
            )
            _atomic_write_text(manifest_path, manifest_content)
            # Any previous split no longer describes the complete dataset.
            (dataset_dir / SPLITS_NAME).unlink(missing_ok=True)

        return {"added": added, "skipped_duplicates": skipped, "total": len(existing)}


@lru_cache(maxsize=1)
def _review_export_validator() -> Draft202012Validator:
    """Load the published v1 contract once for review-import validation."""
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "planline-detection-review-v1.schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"Planline review schema is unavailable or invalid: {schema_path}") from exc
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _validate_review_export(review: dict[str, Any]) -> None:
    validator = _review_export_validator()
    errors = sorted(
        validator.iter_errors(review),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        first = errors[0]
        location = "/".join(map(str, first.absolute_path)) or "$"
        raise ValueError(f"Review JSON does not match the Planline review schema at {location}: {first.message}")

    detections = {detection["id"]: detection for detection in review["detections"]}
    coordinate_keys = ("x1", "y1", "x2", "y2")
    for item in review["manual_dimension_text_review"]:
        detection_id = item["detection_id"]
        detection = detections.get(detection_id)
        if detection is None:
            raise ValueError(f"Review dimension {detection_id} is not present in the detector output.")
        region_bbox = item["bbox"]
        detection_bbox = detection["bbox"]
        if any(
            abs(float(region_bbox[key]) - float(detection_bbox[key])) > 0.01
            for key in coordinate_keys
        ):
            raise ValueError(
                f"Review dimension {detection_id} has a bounding box that does not match its detector region."
            )
        crop_bbox = item["crop_bbox"]
        if crop_bbox is None:
            continue
        if (
            float(crop_bbox["x1"]) > float(region_bbox["x1"])
            or float(crop_bbox["y1"]) > float(region_bbox["y1"])
            or float(crop_bbox["x2"]) < float(region_bbox["x2"])
            or float(crop_bbox["y2"]) < float(region_bbox["y2"])
        ):
            raise ValueError(f"Crop bounds for {detection_id} do not contain its detector region.")


def export_review_crops(
    review_path: Path,
    image_path: Path,
    output_dir: Path,
    *,
    text_style: str = "handwritten",
    source_id: str | None = None,
    writer_id: str | None = None,
) -> dict[str, int]:
    """Extract only verified manual labels from a Planline review export."""
    try:
        review = json.loads(review_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Review file is not valid JSON: {review_path}") from exc
    if not isinstance(review, dict) or review.get("schema_version") != REVIEW_SCHEMA:
        raise ValueError(f"Review must use {REVIEW_SCHEMA}.")
    _validate_review_export(review)
    if text_style not in {"handwritten", "printed", "all"}:
        raise ValueError("text_style must be handwritten, printed or all.")

    image = _decode_raster(image_path)
    height, width = image.shape[:2]
    source = review.get("source")
    if not isinstance(source, dict):
        raise ValueError("Review JSON is missing source metadata.")
    if source.get("image_width_px") != width or source.get("image_height_px") != height:
        raise ValueError(
            "The supplied image dimensions do not match the review export. "
            "Use the exact raster image/page that was analysed."
        )

    source_sha = _sha256_file(image_path)
    source_perceptual_hash = _perceptual_hash(image)
    stable_source_id = (source_id or f"sha256:{source_sha}").strip()
    if not stable_source_id:
        raise ValueError("source_id cannot be empty.")
    stable_writer_id = _normalise_writer(writer_id)
    source_filename = source.get("filename") or image_path.name
    review_items = review.get("manual_dimension_text_review")
    if not isinstance(review_items, list):
        raise ValueError("Review JSON is missing manual_dimension_text_review.")

    new_entries: list[tuple[dict[str, Any], bytes]] = []
    skipped_unverified = 0
    skipped_style = 0
    skipped_blank = 0
    skipped_no_crop = 0

    for item in review_items:
        if not isinstance(item, dict):
            continue
        if item.get("verified") is not True:
            skipped_unverified += 1
            continue
        style = item.get("text_style", "unknown")
        if style not in VALID_STYLES:
            style = "unknown"
        if text_style != "all" and style != text_style:
            skipped_style += 1
            continue
        label = item.get("raw_text")
        if not isinstance(label, str) or not label.strip():
            skipped_blank += 1
            continue
        try:
            label, stable_source_id, stable_writer_id, style = _validate_annotation_fields(
                label,
                stable_source_id,
                stable_writer_id,
                style,
            )
        except ValueError as exc:
            raise ValueError(f"Invalid review transcription: {exc}") from exc
        detection_id = item.get("detection_id")
        if not isinstance(detection_id, str) or not detection_id:
            skipped_no_crop += 1
            continue
        bounds = item.get("crop_bbox")
        if not isinstance(bounds, dict):
            skipped_no_crop += 1
            continue
        try:
            x1, y1, x2, y2 = (int(bounds[key]) for key in ("x1", "y1", "x2", "y2"))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid crop_bbox for {detection_id}.") from exc
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            raise ValueError(f"Crop bounds for {detection_id} fall outside the source image.")

        crop_image = image[y1:y2, x1:x2]
        crop_bytes = _encode_png(crop_image)
        crop_sha = _sha256_bytes(crop_bytes)
        crop_perceptual_hash = _perceptual_hash(crop_image)
        crop_perceptual_hashes = _perceptual_hash_variants(crop_image)
        crop_id = _crop_id(stable_source_id, crop_sha, label.strip(), stable_writer_id, detection_id)
        image_rel = f"images/{crop_id}.png"
        entry = {
            "dataset_schema_version": DATASET_SCHEMA,
            "crop_id": crop_id,
            "image_path": image_rel,
            "text": label.strip(),
            "text_style": style,
            "verified": True,
            "source_id": stable_source_id,
            "source_sha256": source_sha,
            "source_phash": source_perceptual_hash,
            "source_filename": str(source_filename),
            "detection_id": detection_id,
            "writer_id": stable_writer_id,
            "crop_bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
            "crop_sha256": crop_sha,
            "crop_phash": crop_perceptual_hash,
            "crop_phashes": crop_perceptual_hashes,
            "origin": "planline_review_export",
        }
        new_entries.append((entry, crop_bytes))

    if not new_entries:
        raise ValueError(
            "No eligible crops found. Mark a non-empty transcription as verified, "
            "set its style to handwritten, and ensure its review export contains crop_bbox data."
        )
    result = _write_entries(output_dir, new_entries)
    result.update({
        "skipped_unverified": skipped_unverified,
        "skipped_style": skipped_style,
        "skipped_blank": skipped_blank,
        "skipped_no_crop": skipped_no_crop,
    })
    return result


def _is_true(value: Any) -> bool:
    return str(value or "").strip().lower() in {"true", "1", "yes", "y"}


def import_crop_csv(
    annotations_path: Path,
    output_dir: Path,
    *,
    text_style: str = "handwritten",
) -> dict[str, int]:
    """Import already-cropped images with an explicitly verified CSV label."""
    if text_style not in {"handwritten", "printed", "all"}:
        raise ValueError("text_style must be handwritten, printed or all.")
    required = {"image", "text", "source_id", "text_style", "verified"}
    new_entries: list[tuple[dict[str, Any], bytes]] = []
    skipped_unverified = 0
    skipped_style = 0
    skipped_blank = 0

    with annotations_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = required - fields
        if missing:
            raise ValueError("CSV is missing required columns: " + ", ".join(sorted(missing)))
        for row_number, row in enumerate(reader, start=2):
            if not _is_true(row.get("verified")):
                skipped_unverified += 1
                continue
            label = (row.get("text") or "").strip()
            if not label:
                skipped_blank += 1
                continue
            style = (row.get("text_style") or "").strip().lower()
            if style not in VALID_STYLES:
                raise ValueError(f"Invalid text_style on CSV row {row_number}: {style!r}")
            if text_style != "all" and style != text_style:
                skipped_style += 1
                continue
            stable_source_id = (row.get("source_id") or "").strip()
            if not stable_source_id:
                raise ValueError(f"source_id is required on CSV row {row_number}.")
            raw_image_path = Path((row.get("image") or "").strip())
            if not str(raw_image_path):
                raise ValueError(f"image is required on CSV row {row_number}.")
            crop_path = raw_image_path if raw_image_path.is_absolute() else annotations_path.parent / raw_image_path
            image = _decode_raster(crop_path)
            crop_bytes = _encode_png(image)
            crop_sha = _sha256_bytes(crop_bytes)
            crop_perceptual_hash = _perceptual_hash(image)
            crop_perceptual_hashes = _perceptual_hash_variants(image)
            writer_id = _normalise_writer(row.get("writer_id"))
            try:
                label, stable_source_id, writer_id, style = _validate_annotation_fields(
                    label,
                    stable_source_id,
                    writer_id,
                    style,
                )
            except ValueError as exc:
                raise ValueError(f"Invalid annotation on CSV row {row_number}: {exc}") from exc
            detection_id = _normalise_writer(row.get("detection_id"))
            crop_id = _crop_id(stable_source_id, crop_sha, label, writer_id, detection_id)
            source_sha = (row.get("source_sha256") or "").strip().lower() or None
            if source_sha is not None and not re.fullmatch(r"[0-9a-f]{64}", source_sha):
                raise ValueError(f"source_sha256 must be a 64-character SHA-256 hex digest on row {row_number}.")
            source_perceptual_hash = (row.get("source_phash") or "").strip().lower() or None
            if source_perceptual_hash is not None and not re.fullmatch(r"[0-9a-f]{16}", source_perceptual_hash):
                raise ValueError(f"source_phash must be a 16-character perceptual hash on row {row_number}.")
            entry = {
                "dataset_schema_version": DATASET_SCHEMA,
                "crop_id": crop_id,
                "image_path": f"images/{crop_id}.png",
                "text": label,
                "text_style": style,
                "verified": True,
                "source_id": stable_source_id,
                "source_sha256": source_sha,
                "source_phash": source_perceptual_hash,
                "source_filename": (row.get("source_filename") or "").strip() or None,
                "detection_id": detection_id,
                "writer_id": writer_id,
                "crop_bbox": None,
                "crop_sha256": crop_sha,
                "crop_phash": crop_perceptual_hash,
                "crop_phashes": crop_perceptual_hashes,
                "origin": "manually_cropped_image",
            }
            new_entries.append((entry, crop_bytes))

    if not new_entries:
        raise ValueError(
            "No eligible CSV rows found. Include verified, non-empty labels and "
            "images with the selected text_style."
        )
    result = _write_entries(output_dir, new_entries)
    result.update({
        "skipped_unverified": skipped_unverified,
        "skipped_style": skipped_style,
        "skipped_blank": skipped_blank,
    })
    return result


def _validate_dataset_unlocked(dataset_dir: Path, *, validate_splits: bool = True) -> dict[str, Any]:
    entries = _read_manifest(dataset_dir)
    if not entries:
        raise ValueError(f"No samples found in {dataset_dir / MANIFEST_NAME}.")
    seen: set[str] = set()
    source_hashes: dict[str, set[str]] = {}
    styles: Counter[str] = Counter()
    groups: set[str] = set()
    writers: set[str] = set()
    labels_by_image_hash: dict[str, tuple[str, str]] = {}

    for index, item in enumerate(entries, start=1):
        crop_id = item.get("crop_id")
        if not isinstance(crop_id, str) or not crop_id:
            raise ValueError(f"Manifest entry {index} has no crop_id.")
        if crop_id in seen:
            raise ValueError(f"Duplicate crop_id in manifest: {crop_id}")
        seen.add(crop_id)
        if item.get("dataset_schema_version") != DATASET_SCHEMA:
            raise ValueError(f"Unsupported dataset schema in sample {crop_id}.")
        label = item.get("text")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"Sample {crop_id} has an empty text label.")
        if item.get("verified") is not True:
            raise ValueError(f"Sample {crop_id} is not manually verified.")
        style = item.get("text_style")
        if not isinstance(style, str) or style not in VALID_STYLES:
            raise ValueError(f"Sample {crop_id} has invalid text_style {style!r}.")
        source_id = item.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError(f"Sample {crop_id} has no source_id.")
        groups.add(source_id)
        raw_writer_id = item.get("writer_id")
        if raw_writer_id is not None and not isinstance(raw_writer_id, str):
            raise ValueError(f"Sample {crop_id} has an invalid writer_id; use a string or null.")
        writer_id = _normalise_writer(raw_writer_id)
        if writer_id:
            writers.add(writer_id)
        for hash_field in ("source_phash", "crop_phash"):
            perceptual_hash = item.get(hash_field)
            if perceptual_hash is not None and (
                not isinstance(perceptual_hash, str)
                or not re.fullmatch(r"[0-9a-f]{16}", perceptual_hash)
            ):
                raise ValueError(f"Sample {crop_id} has an invalid {hash_field}.")
        crop_hash_variants = item.get("crop_phashes")
        if crop_hash_variants is not None and (
            not isinstance(crop_hash_variants, list)
            or any(
                not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{16}", value)
                for value in crop_hash_variants
            )
        ):
            raise ValueError(f"Sample {crop_id} has invalid crop_phashes.")
        source_sha = item.get("source_sha256")
        if source_sha not in (None, ""):
            if (
                not isinstance(source_sha, str)
                or not re.fullmatch(r"[0-9a-f]{64}", source_sha)
            ):
                raise ValueError(f"Sample {crop_id} has an invalid source_sha256.")
            source_hashes.setdefault(source_id, set()).add(source_sha)
        if len(source_hashes.get(source_id, set())) > 1:
            raise ValueError(f"source_id {source_id!r} maps to more than one source SHA-256.")

        image_rel = item.get("image_path")
        try:
            image_path = _dataset_image_path(dataset_dir, image_rel)
        except ValueError as exc:
            raise ValueError(f"Sample {crop_id} has an unsafe image_path: {exc}") from exc
        if not image_path.is_file():
            raise ValueError(f"Image file is missing for sample {crop_id}: {image_rel}")
        image = _decode_raster(image_path)
        actual_hash = _sha256_file(image_path)
        stored_hash = item.get("crop_sha256")
        if stored_hash not in (None, ""):
            if (
                not isinstance(stored_hash, str)
                or not re.fullmatch(r"[0-9a-f]{64}", stored_hash)
            ):
                raise ValueError(f"Sample {crop_id} has an invalid crop_sha256.")
            if actual_hash != stored_hash:
                raise ValueError(f"Image checksum mismatch for sample {crop_id}.")
        previous_image = labels_by_image_hash.get(actual_hash)
        if previous_image is not None and previous_image[0] != label.strip():
            raise ValueError(
                f"Identical crop image is stored with conflicting transcriptions in "
                f"samples {previous_image[1]} and {crop_id}."
            )
        labels_by_image_hash[actual_hash] = (label.strip(), crop_id)
        if image.shape[0] < 1 or image.shape[1] < 1:
            raise ValueError(f"Image dimensions are invalid for sample {crop_id}.")
        styles[style] += 1

    split_path = dataset_dir / SPLITS_NAME
    if split_path.exists() and validate_splits:
        try:
            split_data = json.loads(split_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{SPLITS_NAME} is not valid JSON.") from exc
        if not isinstance(split_data, dict):
            raise ValueError(f"{SPLITS_NAME} must contain a JSON object.")
        assignments = split_data.get("assignments")
        if not isinstance(assignments, dict):
            raise ValueError(f"{SPLITS_NAME} must contain an assignments object.")
        if split_data.get("dataset_schema_version") != DATASET_SCHEMA:
            raise ValueError(f"{SPLITS_NAME} has an unsupported dataset schema version.")
        current_ids = {item["crop_id"] for item in entries}
        if set(assignments) != current_ids:
            raise ValueError("splits.json is stale; regenerate splits after changing the manifest.")
        allowed_splits = {"train", "validation", "test"}
        warnings_out = split_data.get("warnings")
        if warnings_out is not None and (
            not isinstance(warnings_out, list)
            or any(not isinstance(warning, str) for warning in warnings_out)
        ):
            raise ValueError("splits.json warnings must be a list of strings.")
        if any(
            not isinstance(split, str) or split not in allowed_splits
            for split in assignments.values()
        ):
            raise ValueError("splits.json contains an unsupported split name.")
        if set(assignments.values()) != allowed_splits:
            raise ValueError(
                "splits.json must assign at least one sample to train, validation and test."
            )
        achieved_ratios = split_data.get("achieved_ratios")
        if achieved_ratios is not None:
            if not isinstance(achieved_ratios, dict) or set(achieved_ratios) != allowed_splits:
                raise ValueError("splits.json achieved_ratios must contain train, validation and test.")
            total_samples = len(entries)
            for split_name in allowed_splits:
                actual_ratio = achieved_ratios[split_name]
                expected_ratio = sum(
                    1 for item in entries if assignments.get(item["crop_id"]) == split_name
                ) / total_samples
                if (
                    isinstance(actual_ratio, bool)
                    or not isinstance(actual_ratio, (int, float))
                    or not np.isfinite(actual_ratio)
                    or abs(float(actual_ratio) - expected_ratio) > 0.00001
                ):
                    raise ValueError("splits.json achieved_ratios do not match its sample assignments.")
        for component in _connected_group_ids(entries, dataset_dir=dataset_dir):
            component_splits = {assignments[crop_id] for crop_id in component}
            if len(component_splits) != 1:
                raise ValueError(
                    "Data leakage: samples sharing a source drawing, writer or identical crop image "
                    "appear in multiple splits."
                )

    return {
        "samples": len(entries),
        "sources": len(groups),
        "writers": len(writers),
        "by_text_style": dict(sorted(styles.items())),
        "dataset_dir": str(dataset_dir),
        "splits_present": split_path.exists(),
    }


def validate_dataset(dataset_dir: Path, *, validate_splits: bool = True) -> dict[str, Any]:
    """Validate a consistent manifest/image/split snapshot against concurrent mutations."""
    with _dataset_mutation_lock(dataset_dir):
        return _validate_dataset_unlocked(dataset_dir, validate_splits=validate_splits)


def _connected_group_ids(
    entries: list[dict[str, Any]],
    *,
    dataset_dir: Path | None = None,
) -> list[list[str]]:
    """Keep shared sources, writers and identical/near-identical images together."""
    parent: dict[str, str] = {}

    def find(key: str) -> str:
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    root = dataset_dir.resolve() if dataset_dir is not None else None
    sample_keys: list[tuple[str, str]] = []
    source_hashes: list[tuple[str, str]] = []
    crop_hashes: list[tuple[str, str]] = []
    for item in entries:
        source_id = item.get("source_id")
        crop_id = item.get("crop_id")
        if not isinstance(source_id, str) or not isinstance(crop_id, str):
            continue
        source_key = f"source:{source_id}"
        find(source_key)
        writer = _normalise_writer(item.get("writer_id"))
        if writer:
            union(source_key, f"writer:{writer}")

        # A drawing re-encoded as PNG/JPEG retains the same perceptual
        # fingerprint even though the raw SHA-256 and default source_id differ.
        source_phash = item.get("source_phash")
        if isinstance(source_phash, str) and re.fullmatch(r"[0-9a-f]{16}", source_phash):
            source_hashes.append((source_phash, source_key))

        crop_phash = item.get("crop_phash")
        crop_hash_variants = item.get("crop_phashes")
        crop_digest = item.get("crop_sha256")
        image_rel = item.get("image_path")
        image_path: Path | None = None
        if root is not None and isinstance(image_rel, str):
            try:
                candidate = _dataset_image_path(dataset_dir, image_rel)
            except ValueError:
                candidate = None
            if candidate is not None and candidate.is_file():
                image_path = candidate

        if image_path is not None:
            # Preserve exact-content identity for old v1 manifests and use a
            # recomputed fingerprint when no perceptual hash was stored.
            if not isinstance(crop_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", crop_digest):
                try:
                    crop_digest = _sha256_file(image_path)
                except OSError:
                    crop_digest = None
            if (
                not isinstance(crop_hash_variants, list)
                or not crop_hash_variants
                or any(
                    not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{16}", value)
                    for value in crop_hash_variants
                )
            ):
                try:
                    decoded_image = _decode_raster(image_path)
                    crop_hash_variants = _perceptual_hash_variants(decoded_image)
                    if not isinstance(crop_phash, str) or not re.fullmatch(r"[0-9a-f]{16}", crop_phash):
                        crop_phash = _perceptual_hash(decoded_image)
                except (OSError, ValueError):
                    crop_hash_variants = []

        if isinstance(crop_digest, str) and re.fullmatch(r"[0-9a-f]{64}", crop_digest):
            union(source_key, f"crop:{crop_digest}")
        if isinstance(crop_phash, str) and re.fullmatch(r"[0-9a-f]{16}", crop_phash):
            crop_hashes.append((crop_phash, source_key))
        if isinstance(crop_hash_variants, list):
            crop_hashes.extend(
                (value, source_key)
                for value in crop_hash_variants
                if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{16}", value)
            )
        sample_keys.append((crop_id, source_key))

    # Near-identical full drawings are compared conservatively; crop pHashes
    # use a slightly wider threshold to catch 1px crop-boundary differences.
    _union_near_hashes(source_hashes, max_distance=3, union=union)
    _union_near_hashes(crop_hashes, max_distance=4, union=union)

    components: dict[str, list[str]] = {}
    for crop_id, key in sample_keys:
        components.setdefault(find(key), []).append(crop_id)
    return list(components.values())


def create_grouped_splits(dataset_dir: Path, *, seed: int = 42, force: bool = False) -> dict[str, Any]:
    """Create deterministic 80/10/10 splits grouped by source drawing and writer."""
    with _dataset_mutation_lock(dataset_dir):
        # A forced rebuild is the recovery path for stale or malformed split
        # metadata. Validate the samples and images independently of that file.
        validate_dataset(dataset_dir, validate_splits=not force)
        existing_path = dataset_dir / SPLITS_NAME
        if existing_path.exists() and not force:
            raise ValueError(f"{SPLITS_NAME} already exists. Use --force to deliberately rebuild it.")
        entries = _read_manifest(dataset_dir)
        components = _connected_group_ids(entries, dataset_dir=dataset_dir)
        if len(components) < 3:
            raise ValueError(
                f"Need at least 3 independent source/writer/image groups for train, validation and test; "
                f"found {len(components)}. Keep collecting distinct drawings, writers and crop images rather than splitting related samples."
            )

        rng = random.Random(seed)
        rng.shuffle(components)
        components.sort(key=len, reverse=True)
        ratios = {"train": 0.8, "validation": 0.1, "test": 0.1}
        counts = {name: 0 for name in ratios}
        assignments: dict[str, str] = {}
        group_counts = {name: 0 for name in ratios}
        for component in components:
            selected = min(ratios, key=lambda name: counts[name] / ratios[name])
            group_counts[selected] += 1
            counts[selected] += len(component)
            for crop_id in component:
                assignments[crop_id] = selected

        total_samples = sum(counts.values())
        achieved_ratios = {
            name: round(counts[name] / total_samples, 6)
            for name in ratios
        }
        warnings_out: list[str] = []
        ratio_tolerance = 0.10
        if any(
            abs(achieved_ratios[name] - ratios[name]) > ratio_tolerance
            for name in ratios
        ):
            warnings_out.append(
                "Achieved split ratios differ materially from the 80/10/10 targets because "
                "source, writer and near-duplicate groups are indivisible; samples were not "
                "separated to force the target proportions."
            )

        result = {
            "dataset_schema_version": DATASET_SCHEMA,
            "seed": seed,
            "grouping_policy": "connected components: samples sharing source_id, writer_id, source-image pHash, exact crop hash or near-identical crop pHash stay in the same split",
            "target_ratios": ratios,
            "achieved_ratios": achieved_ratios,
            "ratio_tolerance": ratio_tolerance,
            "warnings": warnings_out,
            "sample_counts": counts,
            "group_counts": group_counts,
            "assignments": assignments,
        }
        _atomic_write_text(
            existing_path,
            json.dumps(result, indent=2, sort_keys=True) + "\n",
        )
        validate_dataset(dataset_dir)
        return result



def _write_manifest_atomic(dataset_dir: Path, entries: list[dict[str, Any]]) -> None:
    manifest_path = dataset_dir / MANIFEST_NAME
    content = "".join(
        json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
        for item in entries
    )
    _atomic_write_text(manifest_path, content)
    (dataset_dir / SPLITS_NAME).unlink(missing_ok=True)


def _validate_annotation_fields(
    text: str, source_id: str, writer_id: str | None, text_style: str
) -> tuple[str, str, str | None, str]:
    label = str(text).strip()
    stable_source_id = str(source_id).strip()
    stable_writer_id = _normalise_writer(writer_id)
    style = str(text_style).strip().lower()
    if not label:
        raise ValueError("Enter the exact text visible in the crop before saving it.")
    if len(label) > 128 or any(character in label for character in "\r\n\t"):
        raise ValueError("Dimension labels must be one line, at most 128 characters, with no tabs.")
    if not stable_source_id or len(stable_source_id) > 128:
        raise ValueError("source_id is required and must be at most 128 characters.")
    if stable_writer_id and len(stable_writer_id) > 128:
        raise ValueError("writer_id must be at most 128 characters.")
    if style not in VALID_STYLES:
        raise ValueError("text_style must be handwritten, printed, unclear or unknown.")
    return label, stable_source_id, stable_writer_id, style


def add_crop_sample(
    dataset_dir: Path,
    image_bytes: bytes,
    filename: str,
    *,
    text: str,
    source_id: str,
    writer_id: str | None = None,
    text_style: str = "handwritten",
) -> dict[str, Any]:
    """Add one user-labelled crop from bytes without persisting the original upload."""
    label, stable_source_id, stable_writer_id, style = _validate_annotation_fields(
        text, source_id, writer_id, text_style
    )
    if not image_bytes:
        raise ValueError("The selected crop image is empty.")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ValueError(f"Crop image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    if Path(filename).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}:
        raise ValueError("Crop images must be PNG, JPG, WEBP or TIFF. PDF is not accepted here.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as probe:
                width, height = probe.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    raise ValueError("Crop image exceeds the configured pixel limit.")
    except ValueError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ValueError("Crop image exceeds the configured pixel limit.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("The selected file is not a readable image.") from exc

    encoded = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("OpenCV could not decode the selected crop image.")
    if image.shape[0] * image.shape[1] > MAX_IMAGE_PIXELS:
        raise ValueError("Crop image exceeds the configured pixel limit.")
    crop_bytes = _encode_png(image)
    crop_sha = _sha256_bytes(crop_bytes)
    crop_perceptual_hash = _perceptual_hash(image)
    crop_perceptual_hashes = _perceptual_hash_variants(image)
    crop_id = _crop_id(stable_source_id, crop_sha, label, stable_writer_id, None)
    entry = {
        "dataset_schema_version": DATASET_SCHEMA,
        "crop_id": crop_id,
        "image_path": f"images/{crop_id}.png",
        "text": label,
        "text_style": style,
        "verified": True,
        "source_id": stable_source_id,
        "source_sha256": None,
        "source_phash": None,
        "source_filename": None,
        "detection_id": None,
        "writer_id": stable_writer_id,
        "crop_bbox": None,
        "crop_sha256": crop_sha,
        "crop_phash": crop_perceptual_hash,
        "crop_phashes": crop_perceptual_hashes,
        "origin": "desktop_ocr_studio",
    }
    result = _write_entries(dataset_dir, [(entry, crop_bytes)])
    result["crop_id"] = crop_id
    return result


def update_crop_sample(
    dataset_dir: Path,
    crop_id: str,
    *,
    text: str,
    source_id: str,
    verified: bool,
    writer_id: str | None = None,
    text_style: str = "handwritten",
) -> dict[str, Any]:
    """Correct a sample label only after the caller explicitly confirms it."""
    if not verified:
        raise ValueError("Only explicitly verified transcriptions can be saved as training labels.")
    with _dataset_mutation_lock(dataset_dir):
        label, stable_source_id, stable_writer_id, style = _validate_annotation_fields(
            text, source_id, writer_id, text_style
        )
        entries = _read_manifest(dataset_dir)
        target = next((item for item in entries if item.get("crop_id") == crop_id), None)
        if target is None:
            raise ValueError(f"Unknown crop_id: {crop_id}")
        target["text"] = label
        target["source_id"] = stable_source_id
        target["writer_id"] = stable_writer_id
        target["text_style"] = style
        target["verified"] = True

        # A manual correction must not create a contradictory label for another
        # crop with identical pixels. Validate before writing the modified manifest.
        _existing_crop_image_labels(dataset_dir, entries)

        source_hashes: dict[str, set[str]] = {}
        for item in entries:
            source_sha = item.get("source_sha256")
            if source_sha:
                source_hashes.setdefault(item["source_id"], set()).add(source_sha)
        for stable_id, hashes in source_hashes.items():
            if len(hashes) > 1:
                raise ValueError(
                    f"source_id {stable_id!r} maps to multiple source images; choose a different source_id."
                )

        _write_manifest_atomic(dataset_dir, entries)
        return {"crop_id": crop_id, "updated": True, "samples": len(entries)}


def delete_crop_sample(dataset_dir: Path, crop_id: str) -> dict[str, Any]:
    """Remove a sample and invalidate any split plan built from the prior manifest."""
    with _dataset_mutation_lock(dataset_dir):
        entries = _read_manifest(dataset_dir)
        target = next((item for item in entries if item.get("crop_id") == crop_id), None)
        if target is None:
            raise ValueError(f"Unknown crop_id: {crop_id}")
        image_path = _dataset_image_path(dataset_dir, target.get("image_path"))
        remaining = [item for item in entries if item.get("crop_id") != crop_id]
        # Older/imported manifests may legitimately reference the same image
        # path from multiple samples. Keep the shared file while any remaining
        # row still points to it.
        image_is_referenced = False
        for item in remaining:
            other_rel = item.get("image_path")
            if not isinstance(other_rel, str):
                continue
            try:
                other_path = _dataset_image_path(dataset_dir, other_rel)
            except ValueError:
                continue
            if other_path == image_path:
                image_is_referenced = True
                break

        _write_manifest_atomic(dataset_dir, remaining)
        if not image_is_referenced:
            image_path.unlink(missing_ok=True)
        return {"deleted": crop_id, "samples": len(remaining)}


def export_paddle_rec_dataset(dataset_dir: Path, output_dir: Path) -> dict[str, Any]:
    """Export one consistent train/validation snapshot in PaddleOCR's TSV format."""
    with _dataset_mutation_lock(dataset_dir):
        return _export_paddle_rec_dataset_locked(dataset_dir, output_dir)


def _export_paddle_rec_dataset_locked(dataset_dir: Path, output_dir: Path) -> dict[str, Any]:
    """Copy a validated split snapshot while the caller holds the dataset lock."""
    validate_dataset(dataset_dir)
    split_path = dataset_dir / SPLITS_NAME
    if not split_path.is_file():
        raise ValueError("Create source/writer-grouped train, validation and test splits first.")
    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    assignments = split_data.get("assignments", {})
    entries = _read_manifest(dataset_dir)
    selected = {
        name: [item for item in entries if assignments.get(item["crop_id"]) == name]
        for name in ("train", "validation")
    }
    if not selected["train"] or not selected["validation"]:
        raise ValueError("The split plan must contain both training and validation samples.")

    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for split_name, samples in selected.items():
        label_path = output_dir / ("train_list.txt" if split_name == "train" else "val_list.txt")
        lines: list[str] = []
        for item in samples:
            label = item["text"]
            if any(character in label for character in "\r\n\t"):
                raise ValueError(
                    f"Sample {item['crop_id']} contains a tab or line break and cannot be exported to PaddleOCR."
                )
            pure = PurePosixPath(item["image_path"])
            if pure.is_absolute() or ".." in pure.parts:
                raise ValueError(f"Unsafe crop image path for {item['crop_id']}.")
            source = (dataset_dir / Path(*pure.parts)).resolve()
            if not source.is_relative_to(dataset_dir.resolve()) or not source.is_file():
                raise ValueError(f"Missing or unsafe crop image for {item['crop_id']}.")
            destination_name = f"{item['crop_id']}.png"
            shutil.copyfile(source, images_dir / destination_name)
            lines.append(f"images/{destination_name}\t{label}")
        label_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        counts[split_name] = len(samples)

    return {
        "output_dir": str(output_dir.resolve()),
        "training_samples": counts["train"],
        "validation_samples": counts["validation"],
        "test_samples": sum(1 for item in entries if assignments.get(item["crop_id"]) == "test"),
        "train_list": str((output_dir / "train_list.txt").resolve()),
        "validation_list": str((output_dir / "val_list.txt").resolve()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare verified Planline dimension-text crops for OCR experiments."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser("export-review", help="Extract verified crops from a Planline review JSON and its source image.")
    export_parser.add_argument("--review", required=True, type=Path)
    export_parser.add_argument("--image", required=True, type=Path, help="Exact raster image/page used for analysis.")
    export_parser.add_argument("--output-dir", required=True, type=Path)
    export_parser.add_argument("--text-style", choices=["handwritten", "printed", "all"], default="handwritten")
    export_parser.add_argument("--source-id", help="Stable ID for this drawing; defaults to the source image SHA-256.")
    export_parser.add_argument("--writer-id", help="Pseudonymous writer ID; samples from one writer stay in one split.")

    import_parser = subparsers.add_parser("import-csv", help="Import manually cropped images with verified labels from a CSV manifest.")
    import_parser.add_argument("--annotations", required=True, type=Path)
    import_parser.add_argument("--output-dir", required=True, type=Path)
    import_parser.add_argument("--text-style", choices=["handwritten", "printed", "all"], default="handwritten")

    validate_parser = subparsers.add_parser("validate", help="Check labels, image files, checksums and split integrity.")
    validate_parser.add_argument("--dataset", required=True, type=Path)

    split_parser = subparsers.add_parser("split", help="Create source/writer-grouped train/validation/test assignments.")
    split_parser.add_argument("--dataset", required=True, type=Path)
    split_parser.add_argument("--seed", type=int, default=42)
    split_parser.add_argument("--force", action="store_true", help="Replace an existing split plan deliberately.")

    args = parser.parse_args(argv)
    try:
        if args.command == "export-review":
            result = export_review_crops(
                args.review, args.image, args.output_dir,
                text_style=args.text_style, source_id=args.source_id, writer_id=args.writer_id,
            )
        elif args.command == "import-csv":
            result = import_crop_csv(args.annotations, args.output_dir, text_style=args.text_style)
        elif args.command == "validate":
            result = validate_dataset(args.dataset)
        else:
            result = create_grouped_splits(args.dataset, seed=args.seed, force=args.force)
    except (OSError, ValueError, cv2.error) as exc:
        print(f"planline dataset: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())