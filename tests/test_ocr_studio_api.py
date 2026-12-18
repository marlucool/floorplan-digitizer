from __future__ import annotations

import builtins
import io
import json
import re
import sys
import types
import zipfile
from pathlib import Path

import numpy as np
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from planline import ocr_studio_api


def _png(color: str | tuple[int, int, int] = "white") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (28, 16), color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_local_ocr_studio_dataset_and_annotation_routes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", tmp_path / "ocr")
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    created = client.post("/api/ocr/datasets", json={"name": "test handwriting"})
    assert created.status_code == 201
    dataset_id = created.json()["dataset_id"]
    for index, writer in enumerate(("writer-a", "writer-b", "writer-c")):
        response = client.post(
            f"/api/ocr/datasets/{dataset_id}/samples",
            files={"file": ("crop.png", _png((20 + index * 61, 30 + index * 43, 40 + index * 29)), "image/png")},
            data={"text": f"{index + 1}200 mm", "source_id": f"plan-{index}", "writer_id": writer,
                  "text_style": "handwritten", "verified": "true"},
        )
        assert response.status_code == 201, response.text
    payload = client.get(f"/api/ocr/datasets/{dataset_id}").json()
    assert payload["summary"]["samples"] == 3
    crop_id = payload["samples"][0]["crop_id"]
    assert client.get(f"/api/ocr/datasets/{dataset_id}/samples/{crop_id}/image").status_code == 200

    splits = client.post(f"/api/ocr/datasets/{dataset_id}/splits", json={"seed": 42, "force": True})
    assert splits.status_code == 200, splits.text
    assert set(splits.json()["splits"]["sample_counts"]) == {"train", "validation", "test"}
    quality = client.get(f"/api/ocr/datasets/{dataset_id}/quality")
    assert quality.status_code == 200, quality.text
    assert quality.json()["sample_count"] == 3
    assert quality.json()["splits"]["present"] is True
    assert "character_frequencies" in quality.json()

    edited = client.patch(
        f"/api/ocr/datasets/{dataset_id}/samples/{crop_id}",
        json={"text": "4,200 mm", "source_id": "plan-0", "writer_id": "writer-a", "text_style": "handwritten", "verified": True},
    )
    assert edited.status_code == 200
    assert edited.json()["dataset"]["summary"]["splits_present"] is False
    deleted = client.delete(f"/api/ocr/datasets/{dataset_id}/samples/{crop_id}")
    assert deleted.status_code == 200
    assert deleted.json()["dataset"]["summary"]["samples"] == 2


def test_dataset_archive_import_and_export_round_trip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", tmp_path / "ocr")
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    created = client.post("/api/ocr/datasets", json={"name": "archive round trip"})
    assert created.status_code == 201
    dataset_id = created.json()["dataset_id"]

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "annotations.csv",
            "image,text,source_id,writer_id,text_style,verified\ncrop.png,4200 mm,plan-a,writer-a,handwritten,true\n",
        )
        archive.writestr("crop.png", _png())

    imported = client.post(
        f"/api/ocr/datasets/{dataset_id}/import-archive",
        files={"file": ("dataset.zip", archive_buffer.getvalue(), "application/zip")},
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["added"] == 1
    assert imported.json()["dataset"]["summary"]["samples"] == 1

    exported = client.get(f"/api/ocr/datasets/{dataset_id}/export")
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        names = set(archive.namelist())
    assert ocr_studio_api.MANIFEST_NAME in names
    assert any(name.startswith("images/") and name.endswith(".png") for name in names)
    assert not any("training_runs" in name or "benchmarks" in name for name in names)


def test_dataset_archive_import_rejects_csv_path_traversal(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", tmp_path / "ocr")
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    dataset_id = client.post("/api/ocr/datasets", json={"name": "unsafe archive"}).json()["dataset_id"]

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr(
            "annotations.csv",
            "image,text,source_id,text_style,verified\n../outside.png,4200,plan-a,handwritten,true\n",
        )
        archive.writestr("outside.png", _png())

    response = client.post(
        f"/api/ocr/datasets/{dataset_id}/import-archive",
        files={"file": ("dataset.zip", archive_buffer.getvalue(), "application/zip")},
    )
    assert response.status_code == 422
    assert "outside the archive" in response.json()["detail"]


def test_import_review_bulk_saves_only_verified_dimension_crops(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", tmp_path / "ocr")
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    dataset_id = client.post("/api/ocr/datasets", json={"name": "review import"}).json()["dataset_id"]
    review = {
        "schema_version": "planline-detection-review/v1",
        "source": {
            "filename": "plan.png",
            "page_index": 0,
            "image_width_px": 28,
            "image_height_px": 16,
        },
        "manual_dimension_text_review": [
            {
                "detection_id": "det-verified",
                "raw_text": "4,200 mm",
                "text_style": "handwritten",
                "verified": True,
                "crop_bbox": {"x1": 2, "y1": 2, "x2": 24, "y2": 14},
            },
            {
                "detection_id": "det-unverified",
                "raw_text": "2500",
                "text_style": "handwritten",
                "verified": False,
                "crop_bbox": {"x1": 2, "y1": 2, "x2": 24, "y2": 14},
            },
        ],
    }
    response = client.post(
        f"/api/ocr/datasets/{dataset_id}/import-review",
        data={"review_json": json.dumps(review), "text_style": "all", "writer_id": "writer-a"},
        files={"file": ("plan.png", _png(), "image/png")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["added"] == 1
    assert response.json()["skipped_unverified"] == 1
    sample = response.json()["dataset"]["samples"][0]
    assert sample["text"] == "4,200 mm"
    assert sample["writer_id"] == "writer-a"
    assert sample["verified"] is True


def test_malformed_split_metadata_does_not_break_dataset_views(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    created = client.post("/api/ocr/datasets", json={"name": "split recovery"})
    assert created.status_code == 201
    dataset_id = created.json()["dataset_id"]
    added = client.post(
        f"/api/ocr/datasets/{dataset_id}/samples",
        files={"file": ("crop.png", _png(), "image/png")},
        data={
            "text": "4200 mm",
            "source_id": "plan-1",
            "writer_id": "writer-1",
            "verified": "true",
        },
    )
    assert added.status_code == 201, added.text

    (root / dataset_id / ocr_studio_api.SPLITS_NAME).write_text("[]", encoding="utf-8")

    detail = client.get(f"/api/ocr/datasets/{dataset_id}")
    listing = client.get("/api/ocr/datasets")
    assert detail.status_code == 200, detail.text
    assert listing.status_code == 200, listing.text
    summary = detail.json()["summary"]
    assert summary["valid"] is False
    assert summary["split_error"] == "splits.json must contain a JSON object."
    assert detail.json()["samples"][0]["split"] is None
    assert listing.json()["datasets"][0]["summary"]["valid"] is False


def test_local_ocr_studio_requires_verified_labels(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", tmp_path / "ocr")
    app = FastAPI(); app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    created = client.post("/api/ocr/datasets", json={"name": "handwriting"}).json()
    response = client.post(
        f"/api/ocr/datasets/{created['dataset_id']}/samples",
        files={"file": ("crop.png", _png(), "image/png")},
        data={"text": "4200", "source_id": "plan-1", "verified": "false"},
    )
    assert response.status_code == 422

    verified = client.post(
        f"/api/ocr/datasets/{created['dataset_id']}/samples",
        files={"file": ("verified.png", _png(), "image/png")},
        data={"text": "4200 mm", "source_id": "plan-1", "verified": "true"},
    )
    assert verified.status_code == 201, verified.text
    crop_id = verified.json()["crop_id"]
    omitted_verification = client.patch(
        f"/api/ocr/datasets/{created['dataset_id']}/samples/{crop_id}",
        json={"text": "4300 mm", "source_id": "plan-1"},
    )
    assert omitted_verification.status_code == 422


def test_ocr_model_list_includes_base_and_local_fine_tuned_models(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "ocr"
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    created = client.post("/api/ocr/datasets", json={"name": "handwriting"}).json()
    dataset_id = created["dataset_id"]
    inference_dir = root / dataset_id / "training_runs" / "012345abcdef" / "inference"
    inference_dir.mkdir(parents=True)
    weights = inference_dir / "inference.pdiparams"

    # A file left behind by an interrupted export must not be offered as a model.
    weights.write_bytes(b"")
    response = client.get("/api/ocr/models")
    assert response.status_code == 200
    models = response.json()["models"]
    assert any(item["model_id"] == "base:PP-OCRv5_mobile_rec" for item in models)
    trained_id = f"trained:{dataset_id}:012345abcdef"
    assert not any(item["model_id"] == trained_id for item in models)
    dataset_payload = client.get(f"/api/ocr/datasets/{dataset_id}").json()
    assert dataset_payload["available_models"] == []

    # Once the export has real parameters, it becomes selectable in both views.
    weights.write_bytes(b"test")
    response = client.get("/api/ocr/models")
    assert response.status_code == 200
    models = response.json()["models"]
    assert any(item["model_id"] == trained_id for item in models)
    dataset_payload = client.get(f"/api/ocr/datasets/{dataset_id}").json()
    assert len(dataset_payload["available_models"]) == 1


def test_ocr_model_catalog_keeps_unaffected_models_when_a_run_directory_disappears(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    root.mkdir()
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)

    removed_runs = root / "dataset-a" / "training_runs"
    removed_runs.mkdir(parents=True)
    valid_inference = root / "dataset-b" / "training_runs" / "012345abcdef" / "inference"
    valid_inference.mkdir(parents=True)
    (valid_inference / "inference.pdiparams").write_bytes(b"valid model")

    original_iterdir = Path.iterdir

    def disappearing_iterdir(path: Path):
        if path == removed_runs:
            raise FileNotFoundError(path)
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", disappearing_iterdir)
    models = ocr_studio_api.list_ocr_recognition_models()["models"]

    assert any(item["kind"] == "base" for item in models)
    assert any(item["model_id"] == "trained:dataset-b:012345abcdef" for item in models)


def test_ocr_model_catalog_keeps_other_models_when_one_weight_file_disappears(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    root.mkdir()
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)

    missing = root / "dataset-a" / "training_runs" / "aaaaaaaaaaaa" / "inference" / "model.pdiparams"
    valid = root / "dataset-b" / "training_runs" / "bbbbbbbbbbbb" / "inference" / "model.pdiparams"
    missing.parent.mkdir(parents=True)
    valid.parent.mkdir(parents=True)
    missing.write_bytes(b"model")
    valid.write_bytes(b"model")

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == missing:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    models = ocr_studio_api.list_ocr_recognition_models()["models"]

    assert not any(item["model_id"] == "trained:dataset-a:aaaaaaaaaaaa" for item in models)
    assert any(item["model_id"] == "trained:dataset-b:bbbbbbbbbbbb" for item in models)
    assert any(item["kind"] == "base" for item in models)


def test_dataset_payload_keeps_models_when_run_mtime_disappears(
    tmp_path: Path, monkeypatch
) -> None:
    dataset_dir = tmp_path / "dataset"
    run_dir = dataset_dir / "training_runs" / "012345abcdef"
    inference_dir = run_dir / "inference"
    inference_dir.mkdir(parents=True)
    (inference_dir / "inference.pdiparams").write_bytes(b"valid model")

    original_stat = Path.stat

    def disappearing_run_stat(path: Path, *args, **kwargs):
        if path == run_dir:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_run_stat)
    payload = ocr_studio_api._dataset_payload("dataset", dataset_dir)

    assert len(payload["available_models"]) == 1
    assert payload["available_models"][0]["label"] == "012345abcdef"


def test_dataset_payload_survives_training_runs_directory_disappearing(
    tmp_path: Path, monkeypatch
) -> None:
    dataset_dir = tmp_path / "dataset"
    runs_dir = dataset_dir / "training_runs"
    runs_dir.mkdir(parents=True)

    original_iterdir = Path.iterdir

    def disappearing_iterdir(path: Path):
        if path == runs_dir:
            raise FileNotFoundError(path)
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", disappearing_iterdir)
    payload = ocr_studio_api._dataset_payload("dataset", dataset_dir)

    assert payload["available_models"] == []


def test_list_ocr_datasets_survives_root_disappearing_during_scan(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    root.mkdir()
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)

    original_iterdir = Path.iterdir

    def disappearing_iterdir(path: Path):
        if path == root:
            raise FileNotFoundError(path)
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", disappearing_iterdir)
    assert ocr_studio_api.list_ocr_datasets()["datasets"] == []


def test_dataset_payload_keeps_corrupt_manifest_visible_for_repair(
    tmp_path: Path
) -> None:
    dataset_dir = tmp_path / "handwriting"
    dataset_dir.mkdir()
    (dataset_dir / ocr_studio_api.MANIFEST_NAME).write_text("{not-json}\n", encoding="utf-8")

    payload = ocr_studio_api._dataset_payload("handwriting", dataset_dir)

    assert payload["samples"] == []
    assert payload["summary"]["valid"] is False
    assert "Invalid JSON" in payload["summary"]["validation_error"]


def test_list_ocr_datasets_keeps_corrupt_manifest_visible_for_repair(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    dataset_dir = root / "handwriting"
    dataset_dir.mkdir(parents=True)
    (dataset_dir / ocr_studio_api.MANIFEST_NAME).write_text("{not-json}\n", encoding="utf-8")
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)

    datasets = ocr_studio_api.list_ocr_datasets()["datasets"]

    assert len(datasets) == 1
    assert datasets[0]["dataset_id"] == "handwriting"
    assert datasets[0]["summary"]["valid"] is False
    assert "Invalid JSON" in datasets[0]["summary"]["validation_error"]


def test_list_ocr_datasets_skips_dataset_removed_during_summary(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    dataset_dir = root / "handwriting"
    dataset_dir.mkdir(parents=True)
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)

    original_read = ocr_studio_api._dataset_summary

    def disappearing_summary(path: Path):
        if path == dataset_dir:
            raise FileNotFoundError(path)
        return original_read(path)

    monkeypatch.setattr(ocr_studio_api, "_dataset_summary", disappearing_summary)
    assert ocr_studio_api.list_ocr_datasets()["datasets"] == []


def test_review_recognition_returns_unverified_crop_predictions(tmp_path, monkeypatch) -> None:
    from planline import api as planline_api

    image = np.full((16, 28, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(
        planline_api,
        "decode_upload",
        lambda data, filename, page_index=0: (image.copy(), {"page_index": page_index}),
    )

    class FakeResult:
        def json(self):
            return {"res": {"rec_text": "4,200 mm", "rec_score": 0.93}}

    selected_models: list[dict[str, str | None]] = []

    class FakeTextRecognition:
        def __init__(self, model_name=None, model_dir=None, device=None):
            selected_models.append({
                "model_name": model_name,
                "model_dir": model_dir,
                "device": device,
            })
            assert model_name in {"PP-OCRv5_mobile_rec", "PP-OCRv5_server_rec"}
            assert device == "cpu"

        def predict(self, input, batch_size=1):
            assert input.shape == (16, 28, 3)
            assert batch_size == 1
            return [FakeResult()]

    fake_module = types.ModuleType("paddleocr")
    fake_module.TextRecognition = FakeTextRecognition
    monkeypatch.setitem(sys.modules, "paddleocr", fake_module)
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    imported: list[str] = []
    original_import = builtins.__import__

    def recording_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in {"torch", "paddleocr"}:
            imported.append(name)
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", recording_import)

    root = tmp_path / "ocr"
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    created = client.post("/api/ocr/datasets", json={"name": "handwriting"})
    assert created.status_code == 201, created.text
    dataset_id = created.json()["dataset_id"]
    review = {
        "schema_version": "planline-detection-review/v1",
        "source": {
            "filename": "plan.png",
            "page_index": 0,
            "image_width_px": 28,
            "image_height_px": 16,
        },
        "analysis": {"preprocessing": {"brightness": 0, "contrast": 1}},
        "manual_dimension_text_review": [
            {
                "detection_id": "det-001",
                "crop_bbox": {"x1": 0, "y1": 0, "x2": 28, "y2": 16},
            }
        ],
    }
    response = client.post(
        "/api/ocr/recognize-review",
        data={
            "review_json": json.dumps(review),
            "model_id": "base:PP-OCRv5_mobile_rec",
            "device": "cpu",
        },
        files={"file": ("plan.png", _png(), "image/png")},
    )
    assert response.status_code == 200, response.text
    assert imported[:2] == ["torch", "paddleocr"]
    payload = response.json()
    assert payload["predictions"] == [
        {"detection_id": "det-001", "text": "4,200 mm", "confidence": 0.93}
    ]
    assert any("unverified suggestions" in note for note in payload["notes"])

    # Fine-tuned exports must retain the model definition that created them;
    # PaddleOCR's default model may not match the exported PP-OCRv5 weights.
    run_dir = root / dataset_id / "training_runs" / "012345abcdef"
    inference_dir = run_dir / "inference"
    inference_dir.mkdir(parents=True)
    (inference_dir / "inference.pdiparams").write_bytes(b"weights")
    (run_dir / "job.json").write_text(
        json.dumps({"model_variant": "server"}), encoding="utf-8"
    )
    trained_response = client.post(
        "/api/ocr/recognize-review",
        data={
            "review_json": json.dumps(review),
            "model_id": f"trained:{dataset_id}:012345abcdef",
            "device": "cpu",
        },
        files={"file": ("plan.png", _png(), "image/png")},
    )
    assert trained_response.status_code == 200, trained_response.text
    trained_payload = trained_response.json()
    assert trained_payload["model_name"] == "PP-OCRv5_server_rec"
    assert trained_payload["model"] == str(inference_dir.resolve())
    assert selected_models == [
        {"model_name": "PP-OCRv5_mobile_rec", "model_dir": None, "device": "cpu"},
        {
            "model_name": "PP-OCRv5_server_rec",
            "model_dir": str(inference_dir.resolve()),
            "device": "cpu",
        },
    ]


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ((3, 8, 20), False),
        ((3, 9, 0), True),
        ((3, 12, 5), True),
        ((3, 13, 18), True),
        ((3, 14, 0), False),
        ((4, 0, 0), False),
    ],
)
def test_paddle_python_compatibility_range(version, expected) -> None:
    assert ocr_studio_api.paddle_python_supported(version) is expected


def test_paddle_gpu_probe_imports_torch_before_paddle(monkeypatch) -> None:
    imported: list[str] = []
    fake_paddle = types.ModuleType("paddle")
    fake_paddle.device = types.SimpleNamespace(
        is_compiled_with_cuda=lambda: False,
        cuda=types.SimpleNamespace(device_count=lambda: 0),
    )
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    monkeypatch.setitem(sys.modules, "paddle", fake_paddle)
    original_import = builtins.__import__

    def recording_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in {"torch", "paddle"}:
            imported.append(name)
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", recording_import)

    assert ocr_studio_api._paddle_gpu_available() is False
    assert imported[:2] == ["torch", "paddle"]


def test_ocr_status_exposes_runtime_compatibility() -> None:
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    response = TestClient(app).get("/api/ocr/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["python_version"]
    assert payload["python_executable"]
    assert isinstance(payload["python_compatible_for_paddle"], bool)
    assert payload["training_supported"] == payload["python_compatible_for_paddle"]
    assert "training_runtime_ready" in payload
    assert "inference_runtime_ready" in payload
    assert payload["training_note"]



def test_windows_installer_uses_ocr_compatible_python_runtime() -> None:
    """The bundled interpreter must remain inside PaddlePaddle's supported range."""
    repository_root = Path(__file__).resolve().parents[1]
    installer_source = (
        repository_root / "packaging" / "windows" / "Program.cs"
    ).read_text(encoding="utf-8")

    match = re.search(
        r'private const string PythonVersion = "(\d+)\.(\d+)\.(\d+)";',
        installer_source,
    )
    assert match is not None, "Windows installer must declare one pinned PythonVersion."
    version = tuple(int(part) for part in match.groups())

    assert ocr_studio_api.paddle_python_supported(version), (
        f"Bundled Python {version} is outside the supported PaddlePaddle range."
    )
    assert "python_version = PythonVersion" in installer_source
    assert "python-{PythonVersion}-amd64.exe" in installer_source
    assert "await IsCompatiblePythonRuntimeAsync(python)" in installer_source
    assert "3.14.10" not in installer_source
    checksum = re.search(
        r'private const string PythonSha256 =\s*"([0-9a-f]{64})";',
        installer_source,
    )
    assert checksum is not None, "Installer must pin a valid 64-character SHA-256."



def test_ocr_jobs_reject_unsupported_python_before_starting(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ocr_studio_api, "paddle_python_supported", lambda: False)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    training = client.post(
        "/api/ocr/datasets/example/train",
        json={"paddleocr_dir": str(tmp_path), "pretrained_model": str(tmp_path / "model.pdparams")},
    )
    benchmark = client.post(
        "/api/ocr/datasets/example/benchmark",
        json={},
    )

    assert training.status_code == 422
    assert "CPython 3.9" in training.json()["detail"]
    assert benchmark.status_code == 422
    assert "CPython 3.9" in benchmark.json()["detail"]



def test_ocr_training_defaults_to_cpu_unless_gpu_is_explicitly_selected() -> None:
    assert ocr_studio_api.StartTrainingRequest(
        paddleocr_dir="paddleocr",
        pretrained_model="model.pdparams",
    ).use_gpu is False


def test_gpu_training_is_rejected_when_paddle_cuda_is_unavailable(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ocr_studio_api, "_require_supported_paddle_python", lambda: None)
    monkeypatch.setattr(ocr_studio_api, "_paddle_gpu_available", lambda: False)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    response = client.post(
        "/api/ocr/datasets/example/train",
        json={
            "paddleocr_dir": str(tmp_path / "PaddleOCR"),
            "pretrained_model": str(tmp_path / "model.pdparams"),
            "use_gpu": True,
        },
    )

    assert response.status_code == 422
    assert "PaddlePaddle GPU support is not available" in response.json()["detail"]


def test_gpu_benchmark_and_recognition_are_rejected_without_cuda(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ocr_studio_api, "_require_supported_paddle_python", lambda: None)
    monkeypatch.setattr(ocr_studio_api, "_paddle_gpu_available", lambda: False)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    benchmark = client.post(
        "/api/ocr/datasets/example/benchmark",
        json={"device": "gpu:0"},
    )
    recognition = client.post(
        "/api/ocr/recognize-review",
        data={"review_json": "{}", "device": "gpu:0"},
        files={"file": ("drawing.png", _png(), "image/png")},
    )

    assert benchmark.status_code == 422
    assert recognition.status_code == 422
    assert "PaddlePaddle GPU support is not available" in benchmark.json()["detail"]
    assert "PaddlePaddle GPU support is not available" in recognition.json()["detail"]


def test_ocr_status_reports_paddle_cuda_availability(monkeypatch) -> None:
    monkeypatch.setattr(ocr_studio_api, "_paddle_gpu_available", lambda: False)
    result = ocr_studio_api.ocr_studio_status()

    assert result["paddle_cuda_available"] is False



def test_training_asset_status_and_prepare_routes(monkeypatch, tmp_path: Path) -> None:
    status = {
        "ready": False,
        "model_variant": "mobile",
        "source_version": "v3.3.1",
        "paddleocr_dir": "",
        "config_path": "",
        "pretrained_model": "",
        "missing": ["source", "weights"],
    }
    prepared = {
        "ready": True,
        "model_variant": "mobile",
        "source_version": "v3.3.1",
        "paddleocr_dir": str(tmp_path / "PaddleOCR"),
        "config_path": str(tmp_path / "config.yml"),
        "pretrained_model": str(tmp_path / "model.pdparams"),
        "missing": [],
    }
    monkeypatch.setattr(ocr_studio_api, "training_assets_status", lambda variant: status)
    monkeypatch.setattr(ocr_studio_api, "ensure_training_assets", lambda variant: prepared)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    current = client.get("/api/ocr/training-assets?model_variant=mobile")
    ready = client.post(
        "/api/ocr/training-assets/prepare",
        json={"model_variant": "mobile"},
    )

    assert current.status_code == 200
    assert current.json()["ready"] is False
    assert ready.status_code == 200
    assert ready.json()["ready"] is True
    assert ready.json()["pretrained_model"] == prepared["pretrained_model"]


def test_training_route_automatically_provisions_missing_asset_paths(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(ocr_studio_api, "_require_supported_paddle_python", lambda: None)
    monkeypatch.setattr(ocr_studio_api, "_paddle_gpu_available", lambda: False)
    monkeypatch.setattr(ocr_studio_api, "_dataset_dir", lambda dataset_id: tmp_path)
    prepared = {
        "paddleocr_dir": str(tmp_path / "PaddleOCR"),
        "pretrained_model": str(tmp_path / "model.pdparams"),
    }
    monkeypatch.setattr(ocr_studio_api, "ensure_training_assets", lambda variant: prepared)
    captured: dict[str, object] = {}

    def fake_start_training(dataset_dir, paddleocr_dir, pretrained_model, **kwargs):
        captured.update({
            "dataset_dir": dataset_dir,
            "paddleocr_dir": paddleocr_dir,
            "pretrained_model": pretrained_model,
            **kwargs,
        })
        return {"job_id": "training-job"}

    monkeypatch.setattr(ocr_studio_api, "start_training_job", fake_start_training)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)

    response = client.post(
        "/api/ocr/datasets/example/train",
        json={"epochs": 2, "batch_size": 4},
    )

    assert response.status_code == 202
    assert response.json()["job_id"] == "training-job"
    assert captured["paddleocr_dir"] == Path(prepared["paddleocr_dir"])
    assert captured["pretrained_model"] == Path(prepared["pretrained_model"])
    assert captured["model_variant"] == "mobile"


def test_dataset_is_published_only_after_manifest_initialisation(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    original_write_text = Path.write_text
    observed_staging_path: Path | None = None

    def inspect_manifest_write(path: Path, data: str, *args, **kwargs):
        nonlocal observed_staging_path
        if path.name == ocr_studio_api.MANIFEST_NAME:
            observed_staging_path = path.parent
            assert path.parent != root / "handwriting"
            assert not (root / "handwriting").exists()
        return original_write_text(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", inspect_manifest_write)
    response = client.post("/api/ocr/datasets", json={"name": "handwriting"})

    assert response.status_code == 201, response.text
    assert observed_staging_path is not None
    assert not observed_staging_path.exists()
    assert (root / "handwriting" / ocr_studio_api.MANIFEST_NAME).is_file()


def test_dataset_initialisation_failure_cleans_only_staging_directory(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "ocr"
    monkeypatch.setattr(ocr_studio_api, "OCR_DATASET_ROOT", root)
    app = FastAPI()
    app.include_router(ocr_studio_api.router)
    client = TestClient(app)
    original_write_text = Path.write_text
    staging_paths: list[Path] = []

    def fail_manifest_write(path: Path, data: str, *args, **kwargs):
        if path.name == ocr_studio_api.MANIFEST_NAME:
            staging_paths.append(path.parent)
            raise OSError("simulated manifest initialisation failure")
        return original_write_text(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_manifest_write)
    response = client.post("/api/ocr/datasets", json={"name": "handwriting"})

    assert response.status_code == 500
    assert not (root / "handwriting").exists()
    assert len(staging_paths) == 1
    assert not staging_paths[0].exists()


def test_async_crop_import_keeps_event_loop_responsive_while_dataset_lock_is_contended(
    monkeypatch, tmp_path: Path
) -> None:
    import asyncio
    import threading
    import time
    from io import BytesIO

    from fastapi import UploadFile

    started = threading.Event()
    release = threading.Event()
    fallback_release = threading.Timer(2.0, release.set)
    captured: list[tuple[Path, str]] = []

    monkeypatch.setattr(ocr_studio_api, "_dataset_dir", lambda _dataset_id: tmp_path)
    monkeypatch.setattr(ocr_studio_api, "_dataset_payload", lambda *_args: {"samples": 1})

    def slow_add_crop_sample(
        dataset_dir: Path,
        image_bytes: bytes,
        filename: str,
        **kwargs,
    ) -> dict[str, object]:
        started.set()
        if not release.wait(timeout=2.5):
            raise TimeoutError("The test did not release the simulated dataset lock.")
        captured.append((dataset_dir, filename))
        return {"crop_id": "crop-test", "bytes": len(image_bytes), **kwargs}

    monkeypatch.setattr(ocr_studio_api, "add_crop_sample", slow_add_crop_sample)

    async def exercise() -> tuple[float, dict[str, object]]:
        fallback_release.start()
        upload = UploadFile(filename="crop.png", file=BytesIO(_png()))
        request = asyncio.create_task(
            ocr_studio_api.add_ocr_crop(
                "handwriting",
                upload,
                text="4200",
                source_id="drawing-1",
                writer_id="writer-1",
                text_style="handwritten",
                verified=True,
            )
        )
        started_at = time.monotonic()
        try:
            worker_started = await asyncio.wait_for(
                asyncio.to_thread(started.wait, 1.0),
                timeout=1.5,
            )
            assert worker_started, "The simulated dataset operation did not start."
            await asyncio.wait_for(asyncio.sleep(0.01), timeout=0.2)
            responsive_elapsed = time.monotonic() - started_at
        finally:
            release.set()
            fallback_release.cancel()
        return responsive_elapsed, await request

    elapsed, result = asyncio.run(exercise())

    assert elapsed < 0.2
    assert result["crop_id"] == "crop-test"
    assert result["dataset"] == {"samples": 1}
    assert captured == [(tmp_path, "crop.png")]


def test_async_archive_import_keeps_event_loop_responsive_during_zip_processing(
    monkeypatch, tmp_path: Path
) -> None:
    import asyncio
    import threading
    import time
    import zipfile
    from io import BytesIO

    from fastapi import UploadFile

    archive_buffer = BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr(
            "annotations.csv",
            "image,text,source_id,text_style,verified\\nsample.png,4200,plan-1,handwritten,true\\n",
        )
        archive.writestr("sample.png", _png())
    archive_bytes = archive_buffer.getvalue()

    started = threading.Event()
    release = threading.Event()
    original_zip_file = ocr_studio_api.zipfile.ZipFile
    imported: list[Path] = []

    def slow_zip_file(*args, **kwargs):
        started.set()
        if not release.wait(timeout=2.5):
            raise TimeoutError("The test did not release simulated ZIP processing.")
        return original_zip_file(*args, **kwargs)

    def fake_import_csv(csv_path: Path, dataset_dir: Path, *, text_style: str):
        assert csv_path.is_file()
        assert (csv_path.parent / "sample.png").is_file()
        imported.append(csv_path)
        return {"samples": 1, "text_style": text_style}

    monkeypatch.setattr(ocr_studio_api, "zipfile", type("ZipModuleProxy", (), {
        "ZipFile": staticmethod(slow_zip_file),
    }))
    monkeypatch.setattr(ocr_studio_api, "_dataset_dir", lambda _dataset_id: tmp_path)
    monkeypatch.setattr(ocr_studio_api, "_dataset_payload", lambda *_args: {"samples": 1})
    monkeypatch.setattr(ocr_studio_api, "import_crop_csv", fake_import_csv)

    async def exercise() -> tuple[float, dict[str, object]]:
        fallback = threading.Timer(2.0, release.set)
        fallback.start()
        request = asyncio.create_task(
            ocr_studio_api.import_ocr_dataset_archive(
                "handwriting",
                UploadFile(filename="dataset.zip", file=BytesIO(archive_bytes)),
                text_style="handwritten",
            )
        )
        started_at = time.monotonic()
        try:
            assert await asyncio.wait_for(asyncio.to_thread(started.wait, 1.0), timeout=1.5)
            await asyncio.wait_for(asyncio.sleep(0.01), timeout=0.2)
            elapsed = time.monotonic() - started_at
        finally:
            release.set()
            fallback.cancel()
        return elapsed, await request

    elapsed, result = asyncio.run(exercise())
    assert elapsed < 0.2
    assert result["samples"] == 1
    assert result["dataset"] == {"samples": 1}
    assert len(imported) == 1


def test_async_review_import_writes_temporary_files_off_event_loop(
    monkeypatch, tmp_path: Path
) -> None:
    import asyncio
    import threading
    import time
    from io import BytesIO

    from fastapi import UploadFile

    started = threading.Event()
    release = threading.Event()
    original_write_bytes = Path.write_bytes
    written: list[Path] = []

    def slow_write_bytes(path: Path, data: bytes) -> int:
        if path.parent.name.startswith("planline-review-import-") and path.name == "source.png":
            started.set()
            if not release.wait(timeout=2.5):
                raise TimeoutError("The test did not release the temporary-file write.")
            written.append(path)
        return original_write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", slow_write_bytes)
    monkeypatch.setattr(ocr_studio_api, "_dataset_dir", lambda _dataset_id: tmp_path)
    monkeypatch.setattr(ocr_studio_api, "_dataset_payload", lambda *_args: {"samples": 2})
    monkeypatch.setattr(
        ocr_studio_api,
        "export_review_crops",
        lambda *_args, **_kwargs: {"samples": 2, "added": 2},
    )

    async def exercise() -> tuple[float, dict[str, object]]:
        fallback = threading.Timer(2.0, release.set)
        fallback.start()
        request = asyncio.create_task(
            ocr_studio_api.import_verified_review_crops(
                "handwriting",
                UploadFile(filename="source.png", file=BytesIO(_png())),
                review_json="{}",
                text_style="handwritten",
                writer_id="writer-1",
            )
        )
        started_at = time.monotonic()
        try:
            assert await asyncio.wait_for(asyncio.to_thread(started.wait, 1.0), timeout=1.5)
            await asyncio.wait_for(asyncio.sleep(0.01), timeout=0.2)
            elapsed = time.monotonic() - started_at
        finally:
            release.set()
            fallback.cancel()
        return elapsed, await request

    elapsed, result = asyncio.run(exercise())
    assert elapsed < 0.2
    assert result["added"] == 2
    assert result["dataset"] == {"samples": 2}
    assert len(written) == 1
    assert not written[0].parent.exists()
