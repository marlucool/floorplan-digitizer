"""Provision pinned PaddleOCR source and official recognition checkpoints."""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import hmac
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

PADDLEOCR_VERSION = "v3.7.0"
# The v3.7.0 tag resolves to this GitHub-verified signed upstream commit.
# Use the immutable commit archive rather than a mutable tag URL.
PADDLEOCR_COMMIT = "b03f46425e8ff4442b268ce449e3eef758146cd4"
# SHA-256 over every tracked path and its Git blob object ID at this signed
# commit. Recompute after extraction so first-download source authenticity is
# checked against a fixed upstream manifest, not a digest learned from cache.
EXPECTED_SOURCE_TREE_MANIFEST_SHA256 = "210a3cce90fdf2aa6981f99e18ac5543d4d6813ddfcf734d9e7d45771b3fc02b"
SOURCE_URL = f"https://github.com/PaddlePaddle/PaddleOCR/archive/{PADDLEOCR_COMMIT}.zip"

# SHA-256 pins for the exact official .pdparams URLs below. These are
# independently published downstream checksums; never replace them with a
# digest computed from the downloaded file itself.
EXPECTED_WEIGHT_SHA256 = {
    "mobile": "04745475b97a1faf029c7442a4c4421b156249b9395814e509bf4a9804e37750",
    "server": "8ce5dfc1294af6ee680d562841a9909257d6a9a9242387c2e8dc50ea8f647143",
}
WEIGHT_BASE_URL = (
    "https://paddle-model-ecology.bj.bcebos.com/"
    "paddlex/official_pretrained_model"
)
MODEL_VARIANTS = {"mobile", "server"}
_MIN_ASSET_BYTES = 1024 * 1024
_MAX_SOURCE_BYTES = 250 * 1024 * 1024
_MAX_SOURCE_EXTRACTED_BYTES = 300 * 1024 * 1024
_MAX_SOURCE_ENTRIES = 5000
_MAX_SOURCE_MEMBER_BYTES = 64 * 1024 * 1024
_MAX_WEIGHT_BYTES = 1024 * 1024 * 1024
_PROVISION_LOCK = threading.RLock()
_ASSET_USE_LOCK = threading.RLock()


@contextmanager
def training_assets_usage_lock(
    cancel_event: threading.Event | None = None,
    *,
    poll_interval: float = 0.1,
    wait: bool = True,
) -> Iterator[bool]:
    """Hold the asset-use lock, optionally supporting cancellation or fail-fast admission."""
    if cancel_event is not None and cancel_event.is_set():
        yield False
        return

    if not wait:
        acquired = _ASSET_USE_LOCK.acquire(blocking=False)
        try:
            yield acquired and not (cancel_event is not None and cancel_event.is_set())
        finally:
            if acquired:
                _ASSET_USE_LOCK.release()
        return

    if cancel_event is None:
        with _ASSET_USE_LOCK:
            yield True
        return

    acquired = False
    try:
        while not cancel_event.is_set():
            acquired = _ASSET_USE_LOCK.acquire(timeout=max(0.01, poll_interval))
            if acquired:
                break
        yield acquired and not cancel_event.is_set()
    finally:
        if acquired:
            _ASSET_USE_LOCK.release()


def classify_managed_training_asset_pair(
    source_dir: Path | str,
    weights_path: Path | str,
    model_variant: str,
    *,
    root: Path | None = None,
) -> bool:
    """Identify managed ownership across both variants and reject mixed pairs."""
    if model_variant not in MODEL_VARIANTS:
        raise ValueError("model_variant must be mobile or server.")

    managed_root = root or training_assets_root()
    source_path = Path(source_dir).expanduser().resolve()
    checkpoint_path = Path(weights_path).expanduser().resolve()
    variant_paths = {
        variant: _paths(managed_root, variant)
        for variant in MODEL_VARIANTS
    }
    managed_source_path = variant_paths[model_variant]["source_dir"].resolve()
    managed_weights_by_variant = {
        variant: paths["weights_path"].resolve()
        for variant, paths in variant_paths.items()
    }

    source_is_managed = source_path == managed_source_path
    managed_checkpoint_variant = next(
        (
            variant
            for variant, path in managed_weights_by_variant.items()
            if checkpoint_path == path
        ),
        None,
    )
    checkpoint_is_managed = managed_checkpoint_variant is not None

    if source_is_managed != checkpoint_is_managed:
        raise ValueError(
            "Use both official managed asset paths together, or provide a fully custom path pair."
        )
    if source_is_managed and managed_checkpoint_variant != model_variant:
        raise ValueError(
            f"The managed checkpoint belongs to the {managed_checkpoint_variant} model, "
            f"not the selected {model_variant} variant."
        )
    return source_is_managed and managed_checkpoint_variant == model_variant


def training_assets_root() -> Path:
    """Keep downloaded source and weights beside, but separate from, user datasets."""
    configured = os.environ.get("PLANLINE_DATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve() / "ocr" / "_training_assets"
    return Path(__file__).resolve().parents[1] / "datasets" / "ocr" / "_training_assets"


def _paths(root: Path, model_variant: str) -> dict[str, Path]:
    if model_variant not in MODEL_VARIANTS:
        raise ValueError("model_variant must be mobile or server.")
    source_dir = root / f"PaddleOCR-{PADDLEOCR_VERSION}"
    config_name = f"PP-OCRv5_{model_variant}_rec.yml"
    config_path = source_dir / "configs" / "rec" / "PP-OCRv5" / config_name
    weights_name = f"PP-OCRv5_{model_variant}_rec_pretrained.pdparams"
    weights_path = root / "weights" / weights_name
    return {
        "root": root,
        "source_dir": source_dir,
        "config_path": config_path,
        "weights_path": weights_path,
        "archive_path": root / "archives" / f"PaddleOCR-{PADDLEOCR_VERSION}.zip",
    }


def training_assets_status(model_variant: str = "mobile", *, root: Path | None = None) -> dict[str, Any]:
    paths = _paths(root or training_assets_root(), model_variant)
    with _PROVISION_LOCK:
        source_ready = (paths["source_dir"] / "tools" / "train.py").is_file()
        config_ready = paths["config_path"].is_file()
        try:
            weights_metadata = paths["weights_path"].stat()
            weights_ready = (
                stat.S_ISREG(weights_metadata.st_mode)
                and weights_metadata.st_size >= _MIN_ASSET_BYTES
            )
        except OSError:
            # The checkpoint can be replaced or removed while the status view is
            # being refreshed; report it as missing and let provisioning repair it.
            weights_ready = False
        missing = []
        if not source_ready or not config_ready:
            missing.append("source")
        if not weights_ready:
            missing.append("weights")
        return {
            "ready": not missing,
            "model_variant": model_variant,
            "source_version": PADDLEOCR_VERSION,
            "paddleocr_dir": str(paths["source_dir"]) if source_ready else "",
            "config_path": str(paths["config_path"]) if config_ready else "",
            "pretrained_model": str(paths["weights_path"]) if weights_ready else "",
            "missing": missing,
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_atomic(
    url: str,
    destination: Path,
    *,
    max_bytes: int,
    expected_sha256: str | None = None,
) -> str:
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("expected_sha256 must be a 64-character lowercase SHA-256 digest.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        cached_metadata = destination.stat()
        cache_is_usable = (
            stat.S_ISREG(cached_metadata.st_mode)
            and _MIN_ASSET_BYTES <= cached_metadata.st_size <= max_bytes
        )
    except OSError:
        cache_is_usable = False

    if cache_is_usable:
        try:
            cached_digest = _sha256_file(destination)
        except OSError:
            # A concurrent cleanup may remove the cached file after stat().
            cached_digest = None
        if cached_digest is not None:
            if expected_sha256 is None or hmac.compare_digest(cached_digest, expected_sha256):
                return cached_digest
            # Never reuse a cached checkpoint whose digest differs from the pin.
            destination.unlink(missing_ok=True)

    temporary = destination.with_name(
        destination.name + f".{os.getpid()}.{threading.get_ident()}.part"
    )
    temporary.unlink(missing_ok=True)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Planline-OCR-Asset-Setup/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise OSError(f"Download returned HTTP {status}: {url}")
            length = response.headers.get("Content-Length")
            if length and int(length) > max_bytes:
                raise ValueError(f"Download exceeds the permitted size: {url}")
            total = 0
            with temporary.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Download exceeds the permitted size: {url}")
                    output.write(chunk)
        if total < _MIN_ASSET_BYTES:
            raise OSError(f"Downloaded asset is unexpectedly small ({total} bytes): {url}")
        digest = _sha256_file(temporary)
        if expected_sha256 is not None and not hmac.compare_digest(digest, expected_sha256):
            raise ValueError(
                f"SHA-256 mismatch for downloaded OCR checkpoint {destination.name}; "
                "the file was discarded."
            )
        os.replace(temporary, destination)
        return digest
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _extract_paddleocr_source(
    archive_path: Path,
    destination: Path,
    *,
    expected_tree_sha256: str | None = None,
) -> None:
    """Extract into a staging directory and verify it before replacing the cache."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_root = Path(tempfile.mkdtemp(prefix="paddleocr-extract-", dir=destination.parent))
    backup_root: Path | None = None
    try:
        with zipfile.ZipFile(archive_path) as archive:
            # Validate central-directory metadata before decompressing entries.
            members = archive.infolist()
            if not members or len(members) > _MAX_SOURCE_ENTRIES:
                raise zipfile.BadZipFile(
                    f"PaddleOCR source archive must contain at most {_MAX_SOURCE_ENTRIES} entries."
                )
            file_members = [member for member in members if not member.is_dir()]
            expanded_bytes = sum(member.file_size for member in file_members)
            if any(member.file_size < 0 for member in file_members):
                raise zipfile.BadZipFile("PaddleOCR source archive contains an invalid entry size.")
            if expanded_bytes > _MAX_SOURCE_EXTRACTED_BYTES:
                raise zipfile.BadZipFile(
                    "PaddleOCR source archive exceeds the permitted expanded size."
                )
            if any(member.file_size > _MAX_SOURCE_MEMBER_BYTES for member in file_members):
                raise zipfile.BadZipFile(
                    "PaddleOCR source archive contains an oversized file."
                )

            bad_member = archive.testzip()
            if bad_member is not None:
                raise zipfile.BadZipFile(f"Corrupt source archive member: {bad_member}")
            prefix = next(
                (
                    PurePosixPath(member.filename).parts[0]
                    for member in members
                    if member.filename.endswith("tools/train.py")
                    and len(PurePosixPath(member.filename).parts) > 1
                ),
                None,
            )
            if prefix is None:
                raise zipfile.BadZipFile("PaddleOCR archive does not contain tools/train.py.")

            root = temporary_root.resolve()
            for member in members:
                parts = PurePosixPath(member.filename).parts
                if not parts or parts[0] != prefix:
                    continue
                relative = Path(*parts[1:])
                if not relative.parts or any(part in {"..", ""} for part in relative.parts):
                    continue
                target = (temporary_root / relative).resolve()
                if not target.is_relative_to(root):
                    raise zipfile.BadZipFile("PaddleOCR source archive contains an unsafe path.")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as input_file, target.open("wb") as output:
                    shutil.copyfileobj(input_file, output)

        if not (temporary_root / "tools" / "train.py").is_file():
            raise zipfile.BadZipFile("Extracted PaddleOCR source is missing tools/train.py.")
        if expected_tree_sha256 is not None:
            actual_tree_sha256 = _source_tree_sha256(temporary_root)
            if actual_tree_sha256 is None or not hmac.compare_digest(
                actual_tree_sha256, expected_tree_sha256
            ):
                raise zipfile.BadZipFile(
                    "Extracted PaddleOCR source does not match the pinned upstream content manifest."
                )

        # Keep the old cache until the candidate tree has passed its pin.
        if destination.exists():
            backup_root = Path(
                tempfile.mkdtemp(prefix="paddleocr-backup-", dir=destination.parent)
            )
            backup_root.rmdir()
            os.replace(destination, backup_root)
        try:
            os.replace(temporary_root, destination)
        except Exception:
            if backup_root is not None and backup_root.exists() and not destination.exists():
                os.replace(backup_root, destination)
                backup_root = None
            raise
        if backup_root is not None:
            shutil.rmtree(backup_root, ignore_errors=True)
            backup_root = None
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)
        if backup_root is not None and backup_root.exists():
            if destination.exists():
                shutil.rmtree(backup_root, ignore_errors=True)
            else:
                os.replace(backup_root, destination)



def _cached_source_manifest_value(paths: dict[str, Path], key: str) -> str | None:
    """Read one pinned-source cache digest from the provisioning record."""
    manifest_path = paths["root"] / "asset_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict) or manifest.get("source_commit") != PADDLEOCR_COMMIT:
        return None
    digest = manifest.get(key)
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    return digest


def _source_tree_sha256(source_dir: Path) -> str | None:
    """Verify every extracted file against the pinned upstream Git blob manifest."""
    if not source_dir.is_dir():
        return None

    # Python bytecode caches are generated runtime artifacts, not upstream
    # source. Remove them before enforcing the exact tracked-file inventory.
    for path in sorted(source_dir.rglob("__pycache__"), key=lambda item: len(item.parts), reverse=True):
        if path.is_symlink():
            raise ValueError(f"PaddleOCR source cache contains a symbolic link: {path.name}")
        if path.is_dir():
            shutil.rmtree(path)
    for path in source_dir.rglob("*.pyc"):
        if path.is_symlink():
            raise ValueError(f"PaddleOCR source cache contains a symbolic link: {path.name}")
        path.unlink(missing_ok=True)

    entries: list[tuple[str, str]] = []
    for path in source_dir.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"PaddleOCR source cache contains a symbolic link: {path.name}")
        if not path.is_file():
            continue
        relative = path.relative_to(source_dir).as_posix()
        size = path.stat().st_size
        blob_digest = hashlib.sha1()
        blob_digest.update(f"blob {size}\0".encode("ascii"))
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                blob_digest.update(block)
        entries.append((relative, blob_digest.hexdigest()))

    # This exact order and representation is used to derive the constant from
    # the recursively enumerated tree of the pinned, verified upstream commit.
    digest = hashlib.sha256()
    for relative, blob_sha in sorted(entries, key=lambda item: item[0]):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(blob_sha.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()

def _prepare_pinned_source(paths: dict[str, Path]) -> tuple[str | None, str]:
    """Verify the local source tree first; the archive is only needed to repair it."""
    archive_path = paths["archive_path"]
    try:
        source_tree_sha256 = _source_tree_sha256(paths["source_dir"])
    except (OSError, ValueError):
        # A rejected cached tree is untrusted cache state, not a fatal setup
        # error. The pinned archive below replaces it through staged verification.
        source_tree_sha256 = None
    source_tree_is_valid = source_tree_sha256 is not None and hmac.compare_digest(
        source_tree_sha256, EXPECTED_SOURCE_TREE_MANIFEST_SHA256
    )

    expected_archive_digest = _cached_source_manifest_value(
        paths, "source_archive_sha256"
    )
    source_archive_sha256: str | None = None

    if archive_path.is_file():
        try:
            cached_archive_digest = _sha256_file(archive_path)
        except OSError:
            cached_archive_digest = None
        if cached_archive_digest is not None and (
            expected_archive_digest is None
            or hmac.compare_digest(cached_archive_digest, expected_archive_digest)
        ):
            source_archive_sha256 = cached_archive_digest
        else:
            archive_path.unlink(missing_ok=True)

    # A verified extracted tree is the source of truth. Do not require a ZIP
    # download just because the optional archive cache was cleaned up.
    if source_tree_is_valid:
        return source_archive_sha256, source_tree_sha256

    if source_archive_sha256 is None:
        archive_path.unlink(missing_ok=True)
        source_archive_sha256 = _download_atomic(
            SOURCE_URL, archive_path, max_bytes=_MAX_SOURCE_BYTES
        )

    try:
        _extract_paddleocr_source(
            archive_path,
            paths["source_dir"],
            expected_tree_sha256=EXPECTED_SOURCE_TREE_MANIFEST_SHA256,
        )
    except zipfile.BadZipFile:
        archive_path.unlink(missing_ok=True)
        source_archive_sha256 = _download_atomic(
            SOURCE_URL, archive_path, max_bytes=_MAX_SOURCE_BYTES
        )
        _extract_paddleocr_source(
            archive_path,
            paths["source_dir"],
            expected_tree_sha256=EXPECTED_SOURCE_TREE_MANIFEST_SHA256,
        )

    source_tree_sha256 = _source_tree_sha256(paths["source_dir"])
    if source_tree_sha256 is None or not hmac.compare_digest(
        source_tree_sha256, EXPECTED_SOURCE_TREE_MANIFEST_SHA256
    ):
        raise OSError(
            "Downloaded PaddleOCR source does not match the pinned upstream commit content manifest."
        )
    return source_archive_sha256, source_tree_sha256



def ensure_training_assets(
    model_variant: str = "mobile",
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """Download and validate the pinned source checkout and matching official weights."""
    paths = _paths(root or training_assets_root(), model_variant)
    with training_assets_usage_lock(), _PROVISION_LOCK:
        paths["root"].mkdir(parents=True, exist_ok=True)
        source_archive_sha256, source_tree_sha256 = _prepare_pinned_source(paths)

        weight_url = f"{WEIGHT_BASE_URL}/PP-OCRv5_{model_variant}_rec_pretrained.pdparams"
        expected_weight_sha256 = EXPECTED_WEIGHT_SHA256[model_variant]
        _download_atomic(
            weight_url,
            paths["weights_path"],
            max_bytes=_MAX_WEIGHT_BYTES,
            expected_sha256=expected_weight_sha256,
        )

        status = training_assets_status(model_variant, root=paths["root"])
        if not status["ready"]:
            raise OSError(
                "PaddleOCR training assets are incomplete after download: "
                + ", ".join(status["missing"])
            )

        manifest = {
            "source_version": PADDLEOCR_VERSION,
            "source_commit": PADDLEOCR_COMMIT,
            "model_variant": model_variant,
            "weights_expected_sha256": expected_weight_sha256,
            "paddleocr_dir": status["paddleocr_dir"],
            "config_path": status["config_path"],
            "pretrained_model": status["pretrained_model"],
            "source_tree_sha256": source_tree_sha256,
            "weights_sha256": _sha256_file(paths["weights_path"]),
        }
        if source_archive_sha256 is not None:
            manifest["source_archive_sha256"] = source_archive_sha256
        manifest_path = paths["root"] / "asset_manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return status
