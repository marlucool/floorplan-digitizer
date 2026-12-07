from __future__ import annotations

import csv
from pathlib import Path

from PIL import Image

from planline.dataset import create_grouped_splits, import_crop_csv
from planline.ocr_quality import audit_dataset


def _make_dataset(tmp_path: Path) -> Path:
    crops = tmp_path / "crops"
    crops.mkdir()
    rows = []
    for index, (source, writer, label) in enumerate([
        ("plan-a", "writer-a", "4,200 mm"),
        ("plan-b", "writer-b", "2750"),
        ("plan-c", "writer-c", "3.65 m"),
        ("plan-a", "writer-a", "4200"),
    ]):
        image_path = crops / f"crop-{index}.png"
        Image.new("RGB", (80, 24), (20 + index * 47, 30 + index * 39, 40 + index * 31)).save(image_path)
        rows.append({
            "image": str(image_path),
            "text": label,
            "source_id": source,
            "writer_id": writer,
            "text_style": "handwritten",
            "verified": "true",
        })
    csv_path = tmp_path / "labels.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    dataset = tmp_path / "dataset"
    import_crop_csv(csv_path, dataset)
    create_grouped_splits(dataset, seed=42)
    return dataset


def test_audit_reports_valid_dataset_and_grouped_splits(tmp_path: Path) -> None:
    report = audit_dataset(_make_dataset(tmp_path))
    assert report["valid"] is True
    assert report["sample_count"] == 4
    assert report["verified_count"] == 4
    assert report["splits"]["present"] is True
    assert report["splits"]["test_independent_groups"] == 1
    assert "4" in report["character_frequencies"]
    assert any(item["code"] == "small_dataset" for item in report["warnings"])
    assert any(item["code"] == "few_test_groups" for item in report["warnings"])


def test_audit_does_not_stringify_null_labels_as_the_literal_none(tmp_path: Path) -> None:
    import json

    dataset = _make_dataset(tmp_path)
    manifest_path = dataset / "manifest.jsonl"
    entries = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines()]
    entries[0]["text"] = None
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )

    report = audit_dataset(dataset)

    assert report["valid"] is False
    assert report["label_length"]["minimum"] == 0
    assert any(item["code"] == "invalid_label_type" for item in report["warnings"])
    assert any(item["code"] == "blank_label" for item in report["warnings"])
    assert "None" not in report["character_frequencies"]


def test_audit_warns_when_split_plan_is_missing(tmp_path: Path) -> None:
    dataset = _make_dataset(tmp_path)
    (dataset / "splits.json").unlink()
    report = audit_dataset(dataset)
    assert any(item["code"] == "missing_splits" for item in report["warnings"])
    assert report["ready_for_training"] is False



def test_audit_reports_split_leakage_instead_of_aborting(tmp_path: Path) -> None:
    import json

    dataset = _make_dataset(tmp_path)
    manifest = [json.loads(line) for line in (dataset / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]
    split_path = dataset / "splits.json"
    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    first, second = manifest[0], manifest[3]
    original_split = split_data["assignments"][first["crop_id"]]
    split_data["assignments"][second["crop_id"]] = "test" if original_split != "test" else "train"
    split_path.write_text(json.dumps(split_data), encoding="utf-8")

    report = audit_dataset(dataset)
    assert report["valid"] is False
    assert any(item["code"] == "split_leakage" for item in report["warnings"])
    assert any(item["code"] == "dataset_validation_failed" for item in report["warnings"])


def test_audit_detects_identical_crop_images_split_across_partitions(tmp_path: Path) -> None:
    crops = tmp_path / "crops"
    crops.mkdir()
    Image.new("RGB", (24, 12), "white").save(crops / "duplicate-a.png")
    Image.new("RGB", (24, 12), "white").save(crops / "duplicate-b.png")
    Image.new("RGB", (24, 12), (220, 30, 30)).save(crops / "unique-a.png")
    Image.new("RGB", (24, 12), (30, 220, 30)).save(crops / "unique-b.png")
    rows = [
        ("duplicate-a.png", "plan-a", "4200"),
        ("duplicate-b.png", "plan-b", "4200"),
        ("unique-a.png", "plan-c", "3100"),
        ("unique-b.png", "plan-d", "2900"),
    ]
    annotations = tmp_path / "labels.csv"
    with annotations.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for image, source_id, text in rows:
            writer.writerow({
                "image": str(crops / image),
                "text": text,
                "source_id": source_id,
                "text_style": "handwritten",
                "verified": "true",
            })
    dataset = tmp_path / "dataset"
    import_crop_csv(annotations, dataset)
    split = create_grouped_splits(dataset, seed=61)
    entries = [__import__("json").loads(line) for line in (dataset / "manifest.jsonl").read_text().splitlines()]
    duplicate_ids = [item["crop_id"] for item in entries if item["source_id"] in {"plan-a", "plan-b"}]
    assert len({split["assignments"][crop_id] for crop_id in duplicate_ids}) == 1

    split["assignments"][duplicate_ids[1]] = (
        "test" if split["assignments"][duplicate_ids[0]] != "test" else "train"
    )
    (dataset / "splits.json").write_text(
        __import__("json").dumps(split), encoding="utf-8"
    )
    report = audit_dataset(dataset)
    assert report["valid"] is False
    assert any(
        item["code"] == "split_leakage" and "identical crop image" in item["message"]
        for item in report["warnings"]
    )


def test_legacy_manifest_audit_hashes_images_for_duplicates_and_split_leakage(tmp_path: Path) -> None:
    import json

    crops = tmp_path / "crops"
    crops.mkdir()
    Image.new("RGB", (24, 12), "white").save(crops / "duplicate-a.png")
    Image.new("RGB", (24, 12), "white").save(crops / "duplicate-b.png")
    Image.new("RGB", (24, 12), (220, 30, 30)).save(crops / "unique-a.png")
    Image.new("RGB", (24, 12), (30, 220, 30)).save(crops / "unique-b.png")
    rows = [
        ("duplicate-a.png", "plan-a", "4200"),
        ("duplicate-b.png", "plan-b", "4200"),
        ("unique-a.png", "plan-c", "3100"),
        ("unique-b.png", "plan-d", "2900"),
    ]
    annotations = tmp_path / "labels.csv"
    with annotations.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for image, source_id, label in rows:
            writer.writerow({
                "image": str(crops / image),
                "text": label,
                "source_id": source_id,
                "text_style": "handwritten",
                "verified": "true",
            })

    dataset = tmp_path / "dataset"
    import_crop_csv(annotations, dataset)
    split = create_grouped_splits(dataset, seed=73)
    manifest_path = dataset / "manifest.jsonl"
    entries = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines()]
    for item in entries:
        item.pop("crop_sha256", None)
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )

    assignments = split["assignments"]
    duplicate_ids = [
        item["crop_id"] for item in entries if item["source_id"] in {"plan-a", "plan-b"}
    ]
    unique_test_id = next(
        item["crop_id"] for item in entries if item["source_id"] == "plan-c"
    )
    unique_train_id = next(
        item["crop_id"] for item in entries if item["source_id"] == "plan-d"
    )
    assignments[duplicate_ids[0]] = "train"
    assignments[duplicate_ids[1]] = "validation"
    assignments[unique_test_id] = "test"
    assignments[unique_train_id] = "train"
    (dataset / "splits.json").write_text(json.dumps(split), encoding="utf-8")

    report = audit_dataset(dataset)

    assert report["duplicate_crop_count"] == 1
    assert report["conflicting_duplicate_image_count"] == 0
    assert report["valid"] is False
    assert any(
        item["code"] == "split_leakage" and "identical crop image" in item["message"]
        for item in report["warnings"]
    )
