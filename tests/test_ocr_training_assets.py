from __future__ import annotations

import hashlib
import os
import pytest
import zipfile
from pathlib import Path

from planline import ocr_training_assets


def test_training_asset_status_requires_source_config_and_nonempty_weights(tmp_path: Path) -> None:
    missing = ocr_training_assets.training_assets_status("mobile", root=tmp_path)
    assert missing["ready"] is False
    assert set(missing["missing"]) == {"source", "weights"}

    source = tmp_path / f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}"
    (source / "tools").mkdir(parents=True)
    (source / "configs" / "rec" / "PP-OCRv5").mkdir(parents=True)
    (source / "tools" / "train.py").write_text("# training entry point", encoding="utf-8")
    (source / "configs" / "rec" / "PP-OCRv5" / "PP-OCRv5_mobile_rec.yml").write_text(
        "Global:\n  use_gpu: true\n", encoding="utf-8"
    )
    weights = tmp_path / "weights" / "PP-OCRv5_mobile_rec_pretrained.pdparams"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"x" * ocr_training_assets._MIN_ASSET_BYTES)

    ready = ocr_training_assets.training_assets_status("mobile", root=tmp_path)
    assert ready["ready"] is True
    assert ready["missing"] == []
    assert Path(ready["config_path"]).is_file()
    assert Path(ready["pretrained_model"]).stat().st_size >= ocr_training_assets._MIN_ASSET_BYTES


def test_training_asset_status_treats_disappearing_checkpoint_as_missing(
    tmp_path: Path, monkeypatch
) -> None:
    paths = ocr_training_assets._paths(tmp_path, "mobile")
    (paths["source_dir"] / "tools").mkdir(parents=True)
    paths["config_path"].parent.mkdir(parents=True)
    paths["source_dir"].joinpath("tools", "train.py").write_text("# train", encoding="utf-8")
    paths["config_path"].write_text("Global: {}", encoding="utf-8")
    paths["weights_path"].parent.mkdir(parents=True)
    paths["weights_path"].write_bytes(b"x" * ocr_training_assets._MIN_ASSET_BYTES)

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == paths["weights_path"]:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    status = ocr_training_assets.training_assets_status("mobile", root=tmp_path)

    assert status["ready"] is False
    assert status["missing"] == ["weights"]


def test_ensure_training_assets_downloads_pinned_source_and_variant_weights(
    tmp_path: Path, monkeypatch
) -> None:
    downloads: list[str] = []

    expected_mobile = hashlib.sha256(b"w" * ocr_training_assets._MIN_ASSET_BYTES).hexdigest()
    expected_server = hashlib.sha256(b"w" * ocr_training_assets._MIN_ASSET_BYTES).hexdigest()
    monkeypatch.setattr(
        ocr_training_assets,
        "EXPECTED_WEIGHT_SHA256",
        {"mobile": expected_mobile, "server": expected_server},
    )
    fixture_source = tmp_path / "expected-paddleocr-tree"
    (fixture_source / "tools").mkdir(parents=True)
    (fixture_source / "tools" / "train.py").write_text("print('train')", encoding="utf-8")
    config = fixture_source / "configs" / "rec" / "PP-OCRv5"
    config.mkdir(parents=True)
    (config / "PP-OCRv5_server_rec.yml").write_bytes(
        b"Global:\n  use_gpu: true\n"
    )
    (fixture_source / "README.md").write_bytes(b"x" * ocr_training_assets._MIN_ASSET_BYTES)
    monkeypatch.setattr(
        ocr_training_assets,
        "EXPECTED_SOURCE_TREE_MANIFEST_SHA256",
        ocr_training_assets._source_tree_sha256(fixture_source),
    )

    def fake_download(
        url: str,
        destination: Path,
        *,
        max_bytes: int,
        expected_sha256: str | None = None,
    ) -> str:
        if destination.is_file() and ocr_training_assets._MIN_ASSET_BYTES <= destination.stat().st_size <= max_bytes:
            return expected_sha256 or ocr_training_assets._sha256_file(destination)
        downloads.append(url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith(".zip"):
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr(
                    f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}/tools/train.py",
                    "print('train')",
                )
                archive.writestr(
                    f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}/configs/rec/PP-OCRv5/PP-OCRv5_server_rec.yml",
                    "Global:\n  use_gpu: true\n",
                )
                archive.writestr(
                    f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}/../escape.txt",
                    "must not escape",
                )
                archive.writestr(
                    f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}/README.md",
                    "x" * ocr_training_assets._MIN_ASSET_BYTES,
                )
        else:
            destination.write_bytes(b"w" * ocr_training_assets._MIN_ASSET_BYTES)
        return expected_sha256 or ocr_training_assets._sha256_file(destination)

    monkeypatch.setattr(ocr_training_assets, "_download_atomic", fake_download)
    result = ocr_training_assets.ensure_training_assets("server", root=tmp_path)

    assert result["ready"] is True
    assert result["model_variant"] == "server"
    assert result["source_version"] == "v3.7.0"
    assert len(downloads) == 2
    assert ocr_training_assets.PADDLEOCR_COMMIT in ocr_training_assets.SOURCE_URL
    assert "refs/tags/" not in ocr_training_assets.SOURCE_URL
    assert downloads[0] == ocr_training_assets.SOURCE_URL
    assert downloads[1].endswith("PP-OCRv5_server_rec_pretrained.pdparams")
    assert not (tmp_path.parent / "escape.txt").exists()
    assert (tmp_path / "asset_manifest.json").is_file()
    manifest = __import__("json").loads((tmp_path / "asset_manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_commit"] == ocr_training_assets.PADDLEOCR_COMMIT
    source_dir = ocr_training_assets._paths(tmp_path, "server")["source_dir"]
    assert manifest["source_tree_sha256"] == ocr_training_assets._source_tree_sha256(source_dir)
    assert manifest["weights_expected_sha256"] == expected_server

    # The cache archive is checked against the prior manifest and the extracted
    # source tree is restored, so an edited training entry point is never reused.
    train_entry = source_dir / "tools" / "train.py"
    train_entry.write_text("raise RuntimeError('tampered cache')", encoding="utf-8")
    again = ocr_training_assets.ensure_training_assets("server", root=tmp_path)
    assert again["ready"] is True
    assert train_entry.read_text(encoding="utf-8") == "print('train')"
    assert len(downloads) == 2

    # A verified extracted tree remains usable when the optional ZIP cache is
    # removed, including when the machine is offline.
    archive_path = ocr_training_assets._paths(tmp_path, "server")["archive_path"]
    archive_path.unlink()
    offline = ocr_training_assets.ensure_training_assets("server", root=tmp_path)
    assert offline["ready"] is True
    assert len(downloads) == 2
    offline_manifest = __import__("json").loads(
        (tmp_path / "asset_manifest.json").read_text(encoding="utf-8")
    )
    assert "source_archive_sha256" not in offline_manifest

    # If both the extracted tree and archive cache are damaged, redownload from
    # the immutable commit and verify the staged source before replacing the cache.
    train_entry.write_text("raise RuntimeError('tampered again')", encoding="utf-8")
    archive_path.write_bytes(b"broken cached archive")
    repaired = ocr_training_assets.ensure_training_assets("server", root=tmp_path)
    assert repaired["ready"] is True
    assert len(downloads) == 3
    assert train_entry.read_text(encoding="utf-8") == "print('train')"



def test_source_extraction_rejects_too_many_archive_entries(tmp_path: Path, monkeypatch) -> None:
    archive_path = tmp_path / "source.zip"
    destination = tmp_path / "PaddleOCR"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("PaddleOCR/tools/train.py", "print('train')")
        archive.writestr("PaddleOCR/README.md", "readme")

    monkeypatch.setattr(ocr_training_assets, "_MAX_SOURCE_ENTRIES", 1)

    with pytest.raises(zipfile.BadZipFile, match="at most 1 entries"):
        ocr_training_assets._extract_paddleocr_source(archive_path, destination)

    assert not destination.exists()


def test_source_extraction_rejects_excessive_expanded_size_before_reading_entries(
    tmp_path: Path, monkeypatch
) -> None:
    archive_path = tmp_path / "source.zip"
    destination = tmp_path / "PaddleOCR"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("PaddleOCR/tools/train.py", "print('train')")
        archive.writestr("PaddleOCR/README.md", "x" * 256)

    monkeypatch.setattr(ocr_training_assets, "_MAX_SOURCE_ENTRIES", 10)
    monkeypatch.setattr(ocr_training_assets, "_MAX_SOURCE_EXTRACTED_BYTES", 128)
    monkeypatch.setattr(
        zipfile.ZipFile,
        "testzip",
        lambda _self: (_ for _ in ()).throw(AssertionError("testzip ran before size validation")),
    )

    with pytest.raises(zipfile.BadZipFile, match="expanded size"):
        ocr_training_assets._extract_paddleocr_source(archive_path, destination)

    assert not destination.exists()


def test_cached_asset_manifest_with_invalid_utf8_is_a_cache_miss(tmp_path: Path) -> None:
    paths = ocr_training_assets._paths(tmp_path, "mobile")
    paths["root"].mkdir(parents=True, exist_ok=True)
    (paths["root"] / "asset_manifest.json").write_bytes(b"\xff")
    assert ocr_training_assets._cached_source_manifest_value(
        paths, "source_archive_sha256"
    ) is None


def test_source_extraction_rejects_unpinned_tree_without_replacing_existing_cache(
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "source.zip"
    destination = tmp_path / "PaddleOCR"
    (destination / "tools").mkdir(parents=True)
    (destination / "tools" / "train.py").write_text("known-good", encoding="utf-8")
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("PaddleOCR/tools/train.py", "untrusted")
        archive.writestr("PaddleOCR/README.md", "not the pinned tree")

    with pytest.raises(zipfile.BadZipFile, match="pinned upstream content manifest"):
        ocr_training_assets._extract_paddleocr_source(
            archive_path,
            destination,
            expected_tree_sha256="0" * 64,
        )

    assert (destination / "tools" / "train.py").read_text(encoding="utf-8") == "known-good"


def test_source_tree_manifest_uses_canonical_git_blob_object_encoding(tmp_path: Path) -> None:
    source = tmp_path / "PaddleOCR"
    source.mkdir()
    (source / "fixture.txt").write_bytes(b"Planline")

    # Independently calculate Git's blob object ID: b"blob <size>\0<content>".
    blob_sha = hashlib.sha1(b"blob 8\0Planline").hexdigest()
    expected = hashlib.sha256(
        b"fixture.txt\0" + blob_sha.encode("ascii") + b"\n"
    ).hexdigest()

    assert ocr_training_assets._source_tree_sha256(source) == expected


def test_source_tree_manifest_matches_git_blob_inventory_and_detects_untracked_files(tmp_path: Path) -> None:
    source = tmp_path / "PaddleOCR"
    (source / "tools").mkdir(parents=True)
    (source / "tools" / "train.py").write_text("print('trusted')", encoding="utf-8")
    expected = ocr_training_assets._source_tree_sha256(source)
    assert expected is not None

    (source / "tools" / "train.py").write_text("print('tampered')", encoding="utf-8")
    assert ocr_training_assets._source_tree_sha256(source) != expected

    (source / "tools" / "train.py").write_text("print('trusted')", encoding="utf-8")
    (source / "untracked.py").write_text("print('extra')", encoding="utf-8")
    assert ocr_training_assets._source_tree_sha256(source) != expected


def test_checkpoint_download_rejects_checksum_mismatch(tmp_path: Path, monkeypatch) -> None:
    payload = b"x" * ocr_training_assets._MIN_ASSET_BYTES

    class FakeResponse:
        status = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, _size: int) -> bytes:
            nonlocal payload
            result, payload = payload, b""
            return result

    monkeypatch.setattr(
        ocr_training_assets.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )
    destination = tmp_path / "weights.pdparams"

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        ocr_training_assets._download_atomic(
            "https://example.invalid/weights.pdparams",
            destination,
            max_bytes=2 * ocr_training_assets._MIN_ASSET_BYTES,
            expected_sha256="0" * 64,
        )

    assert not destination.exists()
    assert not list(tmp_path.glob("*.part"))


def test_checkpoint_download_recovers_when_cached_file_disappears_after_lookup(
    tmp_path: Path, monkeypatch
) -> None:
    downloaded = (b"new-checkpoint" * ((ocr_training_assets._MIN_ASSET_BYTES // 14) + 1))[:ocr_training_assets._MIN_ASSET_BYTES]
    payload = downloaded
    destination = tmp_path / "weights.pdparams"
    destination.write_bytes(b"old" * ((ocr_training_assets._MIN_ASSET_BYTES // 3) + 1))

    class FakeResponse:
        status = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, size: int) -> bytes:
            nonlocal payload
            result, payload = payload[:size], payload[size:]
            return result

    original_stat = Path.stat
    disappeared = False

    def disappear_once(path: Path, *args, **kwargs):
        nonlocal disappeared
        if path == destination and not disappeared:
            disappeared = True
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappear_once)
    monkeypatch.setattr(
        ocr_training_assets.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )
    expected = hashlib.sha256(payload).hexdigest()

    digest = ocr_training_assets._download_atomic(
        "https://example.invalid/weights.pdparams",
        destination,
        max_bytes=2 * ocr_training_assets._MIN_ASSET_BYTES,
        expected_sha256=expected,
    )

    assert disappeared is True
    assert digest == expected
    assert destination.read_bytes() == downloaded


def test_cached_checkpoint_is_rejected_when_hash_does_not_match(
    tmp_path: Path, monkeypatch
) -> None:
    payload = b"cached" * ((ocr_training_assets._MIN_ASSET_BYTES + 5) // 6)
    destination = tmp_path / "weights.pdparams"
    destination.write_bytes(payload)

    class FakeResponse:
        status = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, _size: int) -> bytes:
            nonlocal payload
            result, payload = payload, b""
            return result

    monkeypatch.setattr(
        ocr_training_assets.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        ocr_training_assets._download_atomic(
            "https://example.invalid/weights.pdparams",
            destination,
            max_bytes=2 * ocr_training_assets._MIN_ASSET_BYTES,
            expected_sha256="0" * 64,
        )

    assert not destination.exists()
    assert not list(tmp_path.glob("*.part"))


def test_training_asset_variant_is_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mobile or server"):
        ocr_training_assets.training_assets_status("invalid", root=tmp_path)

@pytest.mark.skipif(os.name != "posix", reason="Creating dangling symlinks is not consistently available on Windows.")
@pytest.mark.parametrize("symlink_kind", ["train.py", "__pycache__", "pyc"])
def test_pinned_source_preparation_repairs_cached_symlink_as_cache_miss(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    symlink_kind: str,
) -> None:
    import os

    paths = ocr_training_assets._paths(tmp_path / "assets", "mobile")
    paths["root"].mkdir(parents=True, exist_ok=True)

    expected_root = tmp_path / "expected"
    (expected_root / "tools").mkdir(parents=True)
    (expected_root / "tools" / "train.py").write_text(
        "print('pinned')\\n",
        encoding="utf-8",
    )
    expected_digest = ocr_training_assets._source_tree_sha256(expected_root)
    assert expected_digest is not None
    monkeypatch.setattr(
        ocr_training_assets,
        "EXPECTED_SOURCE_TREE_MANIFEST_SHA256",
        expected_digest,
    )

    paths["source_dir"].mkdir(parents=True)
    if symlink_kind == "train.py":
        (paths["source_dir"] / "tools").mkdir()
        link = paths["source_dir"] / "tools" / "train.py"
        link.symlink_to(tmp_path / "missing-train.py")
    elif symlink_kind == "__pycache__":
        link = paths["source_dir"] / "__pycache__"
        link.symlink_to(tmp_path / "missing-pycache", target_is_directory=True)
    else:
        link = paths["source_dir"] / "stale.pyc"
        link.symlink_to(tmp_path / "missing-bytecode.pyc")

    archive_path = paths["archive_path"]
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(
            f"PaddleOCR-{ocr_training_assets.PADDLEOCR_VERSION}/tools/train.py",
            "print('pinned')\\n",
        )

    source_digest, tree_digest = ocr_training_assets._prepare_pinned_source(paths)

    assert source_digest == hashlib.sha256(archive_path.read_bytes()).hexdigest()
    assert tree_digest == expected_digest
    assert not link.is_symlink()
    assert (paths["source_dir"] / "tools" / "train.py").read_text(encoding="utf-8") == "print('pinned')\\n"

@pytest.mark.parametrize(
    ("source_kind", "checkpoint_variant", "selected_variant", "expected"),
    [
        ("managed", "mobile", "mobile", True),
        ("custom", None, "mobile", False),
        ("managed", "server", "mobile", "reject"),
        ("custom", "mobile", "mobile", "reject"),
        ("managed", None, "mobile", "reject"),
    ],
)
def test_managed_training_asset_pair_classification(
    tmp_path: Path,
    source_kind: str,
    checkpoint_variant: str | None,
    selected_variant: str,
    expected: bool | str,
) -> None:
    root = tmp_path / "managed"
    selected_paths = ocr_training_assets._paths(root, selected_variant)
    source = (
        selected_paths["source_dir"]
        if source_kind == "managed"
        else tmp_path / "custom" / "PaddleOCR"
    )
    weights = (
        ocr_training_assets._paths(root, checkpoint_variant)["weights_path"]
        if checkpoint_variant is not None
        else tmp_path / "custom" / "weights.pdparams"
    )

    if expected == "reject":
        with pytest.raises(ValueError, match="managed asset paths|managed checkpoint"):
            ocr_training_assets.classify_managed_training_asset_pair(
                source,
                weights,
                selected_variant,
                root=root,
            )
    else:
        assert ocr_training_assets.classify_managed_training_asset_pair(
            source,
            weights,
            selected_variant,
            root=root,
        ) is expected
