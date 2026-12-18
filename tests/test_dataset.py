from __future__ import annotations

import csv
import io
import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import planline.dataset as dataset_module
from PIL import Image

from planline.dataset import (
    _atomic_write_text,
    add_crop_sample,
    create_grouped_splits,
    delete_crop_sample,
    export_review_crops,
    import_crop_csv,
    update_crop_sample,
    validate_dataset,
)


def _write_source(path: Path, size: tuple[int, int] = (40, 30)) -> None:
    image = Image.new("RGB", size, "white")
    for x in range(5, 15):
        for y in range(6, 14):
            image.putpixel((x, y), (255, 0, 0))
    image.save(path)


def _review(width: int = 40, height: int = 30) -> dict:
    return {
        "schema_version": "planline-detection-review/v1",
        "source": {
            "filename": "survey.png",
            "image_width_px": width,
            "image_height_px": height,
        },
        "manual_dimension_text_review": [
            {
                "detection_id": "det-001",
                "raw_text": " 4,200 mm ",
                "text_style": "handwritten",
                "verified": True,
                "crop_bbox": {"x1": 4, "y1": 5, "x2": 16, "y2": 15},
            },
            {
                "detection_id": "det-002",
                "raw_text": "2500",
                "text_style": "handwritten",
                "verified": False,
                "crop_bbox": {"x1": 1, "y1": 1, "x2": 10, "y2": 10},
            },
            {
                "detection_id": "det-003",
                "raw_text": "3000",
                "text_style": "printed",
                "verified": True,
                "crop_bbox": {"x1": 1, "y1": 1, "x2": 10, "y2": 10},
            },
            {
                "detection_id": "det-004",
                "raw_text": "",
                "text_style": "handwritten",
                "verified": True,
                "crop_bbox": {"x1": 1, "y1": 1, "x2": 10, "y2": 10},
            },
        ],
    }


def test_export_review_uses_only_verified_handwritten_full_strings(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    output = tmp_path / "dataset"
    _write_source(source)
    review_path.write_text(json.dumps(_review()), encoding="utf-8")

    result = export_review_crops(
        review_path, source, output, writer_id="writer-A"
    )

    assert result["added"] == 1
    assert result["skipped_unverified"] == 1
    assert result["skipped_style"] == 1
    assert result["skipped_blank"] == 1
    rows = [json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["text"] == "4,200 mm"
    assert rows[0]["writer_id"] == "writer-A"
    assert rows[0]["source_id"].startswith("sha256:")
    assert rows[0]["origin"] == "planline_review_export"
    assert (output / rows[0]["image_path"]).is_file()
    assert validate_dataset(output)["samples"] == 1


def test_export_review_requires_exact_source_dimensions(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    _write_source(source)
    review_path.write_text(json.dumps(_review(width=99)), encoding="utf-8")

    with pytest.raises(ValueError, match="dimensions do not match"):
        export_review_crops(review_path, source, tmp_path / "dataset")


def test_export_review_rejects_out_of_bounds_crop(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    payload = _review()
    payload["manual_dimension_text_review"][0]["crop_bbox"] = {
        "x1": 1, "y1": 1, "x2": 90, "y2": 90
    }
    _write_source(source)
    review_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="fall outside"):
        export_review_crops(review_path, source, tmp_path / "dataset")


def test_review_export_is_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    output = tmp_path / "dataset"
    _write_source(source)
    review_path.write_text(json.dumps(_review()), encoding="utf-8")

    first = export_review_crops(review_path, source, output)
    second = export_review_crops(review_path, source, output)

    assert first["added"] == 1
    assert second["added"] == 0
    assert second["skipped_duplicates"] == 1
    assert len((output / "manifest.jsonl").read_text().splitlines()) == 1


def test_import_csv_accepts_manual_crops_and_skips_unverified(tmp_path: Path) -> None:
    crop = tmp_path / "crop.png"
    Image.new("RGB", (18, 12), "white").save(crop)
    csv_path = tmp_path / "labels.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["image", "text", "source_id", "writer_id", "text_style", "verified"],
        )
        writer.writeheader()
        writer.writerow({
            "image": "crop.png", "text": "3.75m", "source_id": "sheet-01",
            "writer_id": "drafter-1", "text_style": "handwritten", "verified": "true",
        })
        writer.writerow({
            "image": "crop.png", "text": "9999", "source_id": "sheet-01",
            "writer_id": "drafter-1", "text_style": "handwritten", "verified": "false",
        })

    output = tmp_path / "dataset"
    result = import_crop_csv(csv_path, output)
    rows = [json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()]

    assert result["added"] == 1
    assert result["skipped_unverified"] == 1
    assert rows[0]["text"] == "3.75m"
    assert rows[0]["source_id"] == "sheet-01"
    assert rows[0]["origin"] == "manually_cropped_image"
    assert validate_dataset(output)["samples"] == 1


def test_grouped_splits_keep_both_sources_and_writers_together(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    rows = [
        ("sheet-A", "writer-1", "4000"),
        ("sheet-B", "writer-1", "4200"),
        ("sheet-C", "writer-2", "3100"),
        ("sheet-D", "writer-3", "2900"),
    ]
    for index in range(len(rows)):
        color = (20 + index * 41, 30 + index * 37, 40 + index * 29)
        Image.new("RGB", (12, 8), color).save(tmp_path / f"crop-{index}.png")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "writer_id", "text_style", "verified"]
        )
        writer.writeheader()
        for index, (source_id, writer_id, text) in enumerate(rows):
            writer.writerow({
                "image": f"crop-{index}.png", "text": text, "source_id": source_id,
                "writer_id": writer_id, "text_style": "handwritten", "verified": "true",
            })

    output = tmp_path / "dataset"
    import_crop_csv(csv_path, output)
    split_data = create_grouped_splits(output, seed=7)
    entries = [json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()]
    assignments = split_data["assignments"]
    writer1_splits = {assignments[item["crop_id"]] for item in entries if item["writer_id"] == "writer-1"}

    assert len(writer1_splits) == 1
    assert set(split_data["sample_counts"]) == {"train", "validation", "test"}
    assert sum(split_data["sample_counts"].values()) == 4
    assert validate_dataset(output)["splits_present"] is True

def test_split_refuses_too_few_independent_sources(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    for index in range(2):
        color = (30 + index * 60, 40 + index * 45, 50 + index * 35)
        Image.new("RGB", (12, 8), color).save(tmp_path / f"crop-{index}.png")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for index in range(2):
            writer.writerow({
                "image": f"crop-{index}.png", "text": str(1000 + index),
                "source_id": f"sheet-{index}", "text_style": "handwritten", "verified": "true",
            })
    output = tmp_path / "dataset"
    import_crop_csv(csv_path, output)

    with pytest.raises(ValueError, match="at least 3 independent"):
        create_grouped_splits(output)

def test_same_source_is_grouped_together_even_with_different_writer_ids(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    rows = [
        ("sheet-A", "writer-1", "4000"),
        ("sheet-A", "writer-2", "4200"),
        ("sheet-B", "writer-3", "3100"),
        ("sheet-C", "writer-4", "2900"),
    ]
    for index in range(len(rows)):
        color = (25 + index * 47, 35 + index * 31, 45 + index * 23)
        Image.new("RGB", (12, 8), color).save(tmp_path / f"crop-{index}.png")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "writer_id", "text_style", "verified"]
        )
        writer.writeheader()
        for index, (source_id, writer_id, text) in enumerate(rows):
            writer.writerow({
                "image": f"crop-{index}.png", "text": text, "source_id": source_id,
                "writer_id": writer_id, "text_style": "handwritten", "verified": "true",
            })

    output = tmp_path / "dataset"
    import_crop_csv(csv_path, output)
    split_data = create_grouped_splits(output, seed=13)
    entries = [json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()]
    assignments = split_data["assignments"]
    same_source_splits = {
        assignments[item["crop_id"]] for item in entries if item["source_id"] == "sheet-A"
    }

    assert len(same_source_splits) == 1
    assert validate_dataset(output)["splits_present"] is True

def test_adding_samples_invalidates_previous_split_file(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    for index in range(3):
        color = (15 + index * 55, 25 + index * 43, 35 + index * 31)
        Image.new("RGB", (12, 8), color).save(tmp_path / f"crop-{index}.png")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for index in range(3):
            writer.writerow({
                "image": f"crop-{index}.png", "text": str(1000 + index),
                "source_id": f"sheet-{index}", "text_style": "handwritten", "verified": "true",
            })

    output = tmp_path / "dataset"
    import_crop_csv(csv_path, output)
    create_grouped_splits(output)
    assert (output / "splits.json").exists()

    next_csv = tmp_path / "next.csv"
    Image.new("RGB", (12, 8), (230, 110, 45)).save(tmp_path / "next-crop.png")
    with next_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        writer.writerow({
            "image": "next-crop.png", "text": "7000", "source_id": "sheet-4",
            "text_style": "handwritten", "verified": "true",
        })
    import_crop_csv(next_csv, output)
    assert not (output / "splits.json").exists()



def test_identical_crop_images_are_grouped_together_across_sources(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    Image.new("RGB", (12, 8), "white").save(tmp_path / "duplicate-a.png")
    # Write identical pixels under another filename to simulate a repeated crop.
    Image.new("RGB", (12, 8), "white").save(tmp_path / "duplicate-b.png")
    for index, color in enumerate(((220, 30, 30), (30, 220, 30))):
        Image.new("RGB", (12, 8), color).save(tmp_path / f"unique-{index}.png")
    rows = [
        ("duplicate-a.png", "sheet-A", "writer-A", "4200"),
        ("duplicate-b.png", "sheet-B", "writer-B", "4200"),
        ("unique-0.png", "sheet-C", "writer-C", "3100"),
        ("unique-1.png", "sheet-D", "writer-D", "2900"),
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "writer_id", "text_style", "verified"]
        )
        writer.writeheader()
        for image, source_id, writer_id, text in rows:
            writer.writerow({
                "image": image, "text": text, "source_id": source_id,
                "writer_id": writer_id, "text_style": "handwritten", "verified": "true",
            })

    output = tmp_path / "dataset"
    import_crop_csv(csv_path, output)
    split = create_grouped_splits(output, seed=17)
    entries = [json.loads(line) for line in (output / "manifest.jsonl").read_text().splitlines()]
    duplicate_ids = [item["crop_id"] for item in entries if item["source_id"] in {"sheet-A", "sheet-B"}]

    assert len(duplicate_ids) == 2
    assert len({split["assignments"][crop_id] for crop_id in duplicate_ids}) == 1
    assert all(count > 0 for count in split["sample_counts"].values())


def test_identical_crop_image_cannot_be_imported_with_conflicting_labels(tmp_path: Path) -> None:
    crop = tmp_path / "same-crop.png"
    Image.new("RGB", (12, 8), "white").save(crop)
    csv_path = tmp_path / "labels.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for source_id, text in (("sheet-A", "4200 mm"), ("sheet-B", "4300 mm")):
            writer.writerow({
                "image": crop.name, "text": text, "source_id": source_id,
                "text_style": "handwritten", "verified": "true",
            })

    with pytest.raises(ValueError, match="Identical crop image already has a different transcription"):
        import_crop_csv(csv_path, tmp_path / "dataset")
def _three_group_dataset(tmp_path: Path) -> Path:
    csv_path = tmp_path / "labels.csv"
    for index in range(3):
        color = (30 + index * 62, 40 + index * 41, 50 + index * 37)
        Image.new("RGB", (12, 8), color).save(tmp_path / f"crop-{index}.png")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for index in range(3):
            writer.writerow({
                "image": f"crop-{index}.png",
                "text": str(1000 + index),
                "source_id": f"sheet-{index}",
                "text_style": "handwritten",
                "verified": "true",
            })
    dataset_dir = tmp_path / "dataset"
    import_crop_csv(csv_path, dataset_dir)
    create_grouped_splits(dataset_dir)
    return dataset_dir

def test_force_rebuild_recovers_stale_split_assignments(tmp_path: Path) -> None:
    dataset_dir = _three_group_dataset(tmp_path)
    split_path = dataset_dir / "splits.json"
    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    split_data["assignments"]["deleted-crop"] = "test"
    split_path.write_text(json.dumps(split_data), encoding="utf-8")

    with pytest.raises(ValueError, match="stale"):
        validate_dataset(dataset_dir)

    rebuilt = create_grouped_splits(dataset_dir, seed=17, force=True)
    current_ids = {
        json.loads(line)["crop_id"]
        for line in (dataset_dir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    }
    assert set(rebuilt["assignments"]) == current_ids
    assert validate_dataset(dataset_dir)["splits_present"] is True


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("[]", "JSON object"),
        ('{"assignments": []}', "assignments object"),
    ],
)
def test_split_validation_rejects_malformed_metadata(
    tmp_path: Path, payload: str, message: str
) -> None:
    dataset_dir = _three_group_dataset(tmp_path)
    (dataset_dir / "splits.json").write_text(payload, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        validate_dataset(dataset_dir)


def test_split_validation_requires_train_validation_and_test_samples(tmp_path: Path) -> None:
    dataset_dir = _three_group_dataset(tmp_path)
    split_path = dataset_dir / "splits.json"
    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    split_data["assignments"] = {
        crop_id: "train" for crop_id in split_data["assignments"]
    }
    split_path.write_text(json.dumps(split_data), encoding="utf-8")

    with pytest.raises(ValueError, match="at least one sample to train, validation and test"):
        validate_dataset(dataset_dir)


def test_legacy_manifest_without_crop_hash_still_groups_identical_images(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    Image.new("RGB", (12, 8), "white").save(tmp_path / "duplicate-a.png")
    Image.new("RGB", (12, 8), "white").save(tmp_path / "duplicate-b.png")
    Image.new("RGB", (12, 8), (220, 30, 30)).save(tmp_path / "unique-0.png")
    Image.new("RGB", (12, 8), (30, 220, 30)).save(tmp_path / "unique-1.png")
    rows = [
        ("duplicate-a.png", "sheet-A", "4200"),
        ("duplicate-b.png", "sheet-B", "4200"),
        ("unique-0.png", "sheet-C", "3100"),
        ("unique-1.png", "sheet-D", "2900"),
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for image, source_id, text in rows:
            writer.writerow({
                "image": image, "text": text, "source_id": source_id,
                "text_style": "handwritten", "verified": "true",
            })
    dataset = tmp_path / "dataset"
    import_crop_csv(csv_path, dataset)

    manifest_path = dataset / "manifest.jsonl"
    entries = [json.loads(line) for line in manifest_path.read_text().splitlines()]
    for item in entries:
        item.pop("crop_sha256", None)
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )

    split = create_grouped_splits(dataset, seed=23)
    duplicate_ids = [
        item["crop_id"] for item in entries
        if item["source_id"] in {"sheet-A", "sheet-B"}
    ]
    assert len({split["assignments"][crop_id] for crop_id in duplicate_ids}) == 1
    assert validate_dataset(dataset)["samples"] == 4


def test_legacy_manifest_import_rejects_conflicting_identical_crop_label(tmp_path: Path) -> None:
    crop = tmp_path / "same-crop.png"
    Image.new("RGB", (12, 8), "white").save(crop)
    first_csv = tmp_path / "first.csv"
    with first_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        writer.writerow({
            "image": crop.name, "text": "4200 mm", "source_id": "sheet-A",
            "text_style": "handwritten", "verified": "true",
        })
    dataset = tmp_path / "dataset"
    import_crop_csv(first_csv, dataset)

    manifest_path = dataset / "manifest.jsonl"
    entries = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines()]
    for item in entries:
        item.pop("crop_sha256", None)
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )

    second_csv = tmp_path / "second.csv"
    with second_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        writer.writerow({
            "image": crop.name, "text": "4300 mm", "source_id": "sheet-B",
            "text_style": "handwritten", "verified": "true",
        })

    with pytest.raises(ValueError, match="Identical crop image already has a different transcription"):
        import_crop_csv(second_csv, dataset)
    assert len(manifest_path.read_text(encoding="utf-8").splitlines()) == 1


def test_editing_sample_cannot_create_conflicting_label_for_identical_image(tmp_path: Path) -> None:
    crop = tmp_path / "same-crop.png"
    Image.new("RGB", (18, 12), "white").save(crop)
    csv_path = tmp_path / "labels.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["image", "text", "source_id", "text_style", "verified"]
        )
        writer.writeheader()
        for source_id in ("sheet-A", "sheet-B"):
            writer.writerow({
                "image": crop.name,
                "text": "4200 mm",
                "source_id": source_id,
                "text_style": "handwritten",
                "verified": "true",
            })

    dataset = tmp_path / "dataset"
    import_crop_csv(csv_path, dataset)
    manifest_path = dataset / "manifest.jsonl"
    before = manifest_path.read_text(encoding="utf-8")
    entries = [json.loads(line) for line in before.splitlines()]
    assert len(entries) == 2

    with pytest.raises(ValueError, match="identical crop images with conflicting transcriptions"):
        update_crop_sample(
            dataset,
            entries[1]["crop_id"],
            text="4300 mm",
            source_id="sheet-B",
            text_style="handwritten",
        )

    assert manifest_path.read_text(encoding="utf-8") == before
    assert validate_dataset(dataset)["samples"] == 2


def test_atomic_text_writer_uses_unique_temporary_files_and_cleans_up(tmp_path: Path) -> None:
    destination = tmp_path / "manifest.jsonl"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(_atomic_write_text, destination, "first\n"),
            executor.submit(_atomic_write_text, destination, "second\n"),
        ]
        for future in futures:
            future.result()

    assert destination.read_text(encoding="utf-8") in {"first\n", "second\n"}
    assert not list(tmp_path.glob(".manifest.jsonl.*.tmp"))





@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_atomic_text_writer_preserves_destination_and_cleans_up_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_point: str,
) -> None:
    destination = tmp_path / "manifest.jsonl"
    destination.write_text("original\n", encoding="utf-8")
    original_fsync = os.fsync
    original_replace = os.replace

    with monkeypatch.context() as patch:
        if failure_point == "fsync":
            patch.setattr(
                dataset_module.os,
                "fsync",
                lambda _fd: (_ for _ in ()).throw(OSError("simulated fsync failure")),
            )
        else:
            patch.setattr(
                dataset_module.os,
                "replace",
                lambda *_args: (_ for _ in ()).throw(OSError("simulated replace failure")),
            )

        with pytest.raises(OSError, match="simulated"):
            _atomic_write_text(destination, "replacement\n")

    assert destination.read_text(encoding="utf-8") == "original\n"
    assert not list(tmp_path.glob(".manifest.jsonl.*.tmp"))

    # The failed write must not poison later writes.
    assert os.fsync is original_fsync
    assert os.replace is original_replace
    _atomic_write_text(destination, "recovered\n")
    assert destination.read_text(encoding="utf-8") == "recovered\n"




@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits are not portable to Windows.")
@pytest.mark.parametrize(
    ("process_umask", "expected_file_mode"),
    [(0o022, 0o644), (0o077, 0o600)],
)
def test_new_dataset_manifest_and_splits_respect_process_umask(
    tmp_path: Path,
    process_umask: int,
    expected_file_mode: int,
) -> None:
    original_umask = os.umask(process_umask)
    try:
        dataset_dir = _three_group_dataset(tmp_path)
    finally:
        os.umask(original_umask)

    manifest_mode = stat.S_IMODE((dataset_dir / "manifest.jsonl").stat().st_mode)
    splits_mode = stat.S_IMODE((dataset_dir / "splits.json").stat().st_mode)
    assert manifest_mode == expected_file_mode
    assert splits_mode == expected_file_mode


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits are not portable to Windows.")


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions are not portable to Windows.")
def test_atomic_text_writer_keeps_existing_private_contents_private_while_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "private-manifest.jsonl"
    destination.write_text("old private labels\\n", encoding="utf-8")
    destination.chmod(0o600)
    original_fsync = os.fsync
    observed_modes: list[int] = []

    def inspect_temporary_permissions(descriptor: int) -> None:
        observed_modes.append(stat.S_IMODE(os.fstat(descriptor).st_mode))
        temporary_files = list(tmp_path.glob(".private-manifest.jsonl.*.tmp"))
        assert len(temporary_files) == 1
        assert stat.S_IMODE(temporary_files[0].stat().st_mode) == 0o600
        original_fsync(descriptor)

    monkeypatch.setattr(dataset_module.os, "fsync", inspect_temporary_permissions)

    _atomic_write_text(destination, "new private labels\\n")

    assert observed_modes == [0o600]
    assert destination.read_text(encoding="utf-8") == "new private labels\\n"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".private-manifest.jsonl.*.tmp"))


def test_atomic_text_writer_preserves_existing_shared_read_permissions(tmp_path: Path) -> None:
    destination = tmp_path / "manifest.jsonl"
    destination.write_text("original\\n", encoding="utf-8")
    destination.chmod(0o640)

    _atomic_write_text(destination, "updated\\n")

    assert destination.read_text(encoding="utf-8") == "updated\\n"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o640


def test_concurrent_crop_additions_preserve_all_manifest_entries(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "dataset"

    def add_sample(index: int) -> str:
        image = io.BytesIO()
        Image.new(
            "RGB",
            (18, 12),
            (index * 13 % 256, index * 37 % 256, index * 71 % 256),
        ).save(image, format="PNG")
        result = add_crop_sample(
            dataset_dir,
            image.getvalue(),
            f"crop-{index}.png",
            text=f"{index + 1000} mm",
            source_id=f"plan-{index}",
            writer_id=f"writer-{index}",
        )
        return result["crop_id"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        crop_ids = list(pool.map(add_sample, range(24)))

    entries = [
        json.loads(line)
        for line in (dataset_dir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 24
    assert len({item["crop_id"] for item in entries}) == 24
    assert set(crop_ids) == {item["crop_id"] for item in entries}
    assert validate_dataset(dataset_dir)["samples"] == 24


def test_deleting_sample_keeps_image_referenced_by_another_manifest_entry(tmp_path: Path) -> None:
    dataset_dir = _three_group_dataset(tmp_path)
    manifest_path = dataset_dir / "manifest.jsonl"
    entries = [
        json.loads(line)
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
    ]
    shared = entries[0]
    survivor = entries[1]
    survivor["image_path"] = shared["image_path"]
    survivor["crop_sha256"] = shared["crop_sha256"]
    survivor["text"] = shared["text"]
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )
    shared_path = dataset_dir / shared["image_path"]
    assert shared_path.is_file()

    result = delete_crop_sample(dataset_dir, shared["crop_id"])

    assert result["samples"] == 2
    assert shared_path.is_file()
    remaining = [
        json.loads(line)
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
    ]
    assert any(item["image_path"] == shared["image_path"] for item in remaining)
    assert validate_dataset(dataset_dir)["samples"] == 2


