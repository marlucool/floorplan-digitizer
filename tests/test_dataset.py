from __future__ import annotations

import csv
import io
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pytest
from PIL import Image

from planline.dataset import (
    _atomic_write_text,
    _connected_group_ids,
    _perceptual_hash,
    _perceptual_hash_variants,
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
    entries = [
        ("det-001", " 4,200 mm ", "handwritten", True, {"x1": 4, "y1": 5, "x2": 16, "y2": 15}),
        ("det-002", "2500", "handwritten", False, {"x1": 1, "y1": 1, "x2": 10, "y2": 10}),
        ("det-003", "3000", "printed", True, {"x1": 1, "y1": 1, "x2": 10, "y2": 10}),
        ("det-004", "", "handwritten", True, {"x1": 1, "y1": 1, "x2": 10, "y2": 10}),
    ]
    detections = []
    review_items = []
    for detection_id, raw_text, style, verified, crop_bbox in entries:
        detector_bbox = (
            {"x1": 5, "y1": 6, "x2": 15, "y2": 14, "width": 10, "height": 8}
            if detection_id == "det-001"
            else {"x1": 2, "y1": 2, "x2": 9, "y2": 9, "width": 7, "height": 7}
        )
        detections.append({
            "id": detection_id,
            "class_name": "dimension_value",
            "confidence": 0.98,
            "bbox": detector_bbox,
        })
        review_items.append({
            "detection_id": detection_id,
            "raw_text": raw_text,
            "text_style": style,
            "verified": verified,
            "detector_confidence": 0.98,
            "bbox": dict(detector_bbox),
            "crop_bbox": {
                **crop_bbox,
                "width": crop_bbox["x2"] - crop_bbox["x1"],
                "height": crop_bbox["y2"] - crop_bbox["y1"],
            },
        })
    return {
        "schema_version": "planline-detection-review/v1",
        "generated_at": "2026-12-08T00:00:00Z",
        "source": {
            "filename": "survey.png",
            "image_width_px": width,
            "image_height_px": height,
            "page_index": 0,
        },
        "analysis": {
            "model": "test-detector",
            "confidence_threshold": 0.25,
            "status": "candidate_detection_only",
            "coordinate_system": "source-image pixels",
        },
        "counts": {"wall": 0, "dimension_line": 0, "dimension_value": 4},
        "detections": detections,
        "limitations": ["Test review export contains candidate detections only."],
        "manual_dimension_text_review": review_items,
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


def test_review_export_rejects_crop_that_does_not_contain_detector_region(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    payload = _review()
    payload["manual_dimension_text_review"][0]["crop_bbox"] = {
        "x1": 7, "y1": 7, "x2": 16, "y2": 15, "width": 9, "height": 8
    }
    _write_source(source)
    review_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="do not contain its detector region"):
        export_review_crops(review_path, source, tmp_path / "dataset")


def test_review_export_rejects_bbox_not_matching_detector_output(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    payload = _review()
    payload["manual_dimension_text_review"][0]["bbox"]["x1"] = 8
    _write_source(source)
    review_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="does not match its detector region"):
        export_review_crops(review_path, source, tmp_path / "dataset")


def test_review_export_rejects_transcription_that_violates_dataset_label_rules(tmp_path: Path) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    payload = _review()
    payload["manual_dimension_text_review"][0]["raw_text"] = "4200\n4800"
    _write_source(source)
    review_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="one line, at most 128 characters"):
        export_review_crops(review_path, source, tmp_path / "dataset")


@pytest.mark.parametrize(
    ("field", "invalid_value", "message"),
    [
        ("text_style", ["handwritten"], "invalid text_style"),
        ("source_sha256", {"value": "not-a-digest"}, "invalid source_sha256"),
        ("source_sha256", 1234, "invalid source_sha256"),
    ],
)
def test_validate_dataset_rejects_wrong_manifest_field_types_as_value_errors(
    tmp_path: Path,
    field: str,
    invalid_value: object,
    message: str,
) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    dataset = tmp_path / "dataset"
    _write_source(source)
    review_path.write_text(json.dumps(_review()), encoding="utf-8")
    export_review_crops(review_path, source, dataset)

    manifest_path = dataset / "manifest.jsonl"
    entry = json.loads(manifest_path.read_text(encoding="utf-8").splitlines()[0])
    entry[field] = invalid_value
    manifest_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        validate_dataset(dataset)


@pytest.mark.parametrize(
    ("field", "invalid_value", "message"),
    [
        ("writer_id", 1234, "invalid writer_id"),
        ("writer_id", {"name": "writer"}, "invalid writer_id"),
        ("crop_sha256", ["not-a-digest"], "invalid crop_sha256"),
        ("image_path", "images\\\\crop.png", "non-portable image_path"),
        ("image_path", "images/crop.png:metadata", "non-portable image_path"),
        ("image_path", "CON.png", "non-portable image_path"),
        ("image_path", "images/trailing./crop.png", "non-portable image_path"),
    ],
)
def test_validate_dataset_rejects_nonportable_or_mistyped_manifest_fields(
    tmp_path: Path,
    field: str,
    invalid_value: object,
    message: str,
) -> None:
    source = tmp_path / "survey.png"
    review_path = tmp_path / "review.json"
    dataset = tmp_path / "dataset"
    _write_source(source)
    review_path.write_text(json.dumps(_review()), encoding="utf-8")
    export_review_crops(review_path, source, dataset)

    manifest_path = dataset / "manifest.jsonl"
    entry = json.loads(manifest_path.read_text(encoding="utf-8").splitlines()[0])
    entry[field] = invalid_value
    manifest_path.write_text(json.dumps(entry) + "\\n", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        validate_dataset(dataset)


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
        "x1": 1, "y1": 1, "x2": 90, "y2": 90, "width": 89, "height": 89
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


def test_perceptual_hash_groups_reencoded_source_and_shifted_crop_copies() -> None:
    entries = [
        {
            "crop_id": "png-copy",
            "source_id": "sha256:png-bytes",
            "source_phash": "0000000000000000",
            "crop_phash": "0000000000000000",
        },
        {
            "crop_id": "jpeg-copy",
            "source_id": "sha256:jpeg-bytes",
            "source_phash": "0000000000000007",
            "crop_phash": "000000000000000f",
        },
        {
            "crop_id": "different-plan",
            "source_id": "sha256:other-bytes",
            "source_phash": "ffffffffffffffff",
            "crop_phash": "ffffffffffffffff",
        },
    ]

    components = _connected_group_ids(entries)
    grouped = next(component for component in components if "png-copy" in component)

    assert set(grouped) == {"png-copy", "jpeg-copy"}
    assert all("different-plan" not in component for component in components if "png-copy" in component)


def test_perceptual_hash_is_stable_across_png_and_jpeg_encodings(tmp_path: Path) -> None:
    import cv2
    import numpy as np

    source = np.full((180, 240, 3), 255, dtype=np.uint8)
    cv2.rectangle(source, (20, 25), (95, 150), (0, 0, 0), 4)
    cv2.line(source, (20, 80), (95, 80), (0, 0, 0), 4)
    cv2.line(source, (130, 25), (210, 25), (0, 0, 0), 4)
    cv2.line(source, (130, 25), (130, 150), (0, 0, 0), 4)
    cv2.line(source, (130, 150), (210, 150), (0, 0, 0), 4)

    png_path = tmp_path / "plan.png"
    jpeg_path = tmp_path / "plan.jpg"
    assert cv2.imwrite(str(png_path), source)
    assert cv2.imwrite(str(jpeg_path), source, [cv2.IMWRITE_JPEG_QUALITY, 90])

    from planline.dataset import _decode_raster
    png_hash = _perceptual_hash(_decode_raster(png_path))
    jpeg_hash = _perceptual_hash(_decode_raster(jpeg_path))

    assert png_hash is not None
    assert jpeg_hash is not None
    assert (int(png_hash, 16) ^ int(jpeg_hash, 16)).bit_count() <= 3


def test_perceptual_hash_groups_crop_images_shifted_by_one_pixel() -> None:
    import cv2
    import numpy as np

    original = np.full((64, 64, 3), 255, dtype=np.uint8)
    cv2.line(original, (13, 12), (13, 52), (0, 0, 0), 5)
    cv2.line(original, (13, 12), (44, 12), (0, 0, 0), 5)
    shifted = np.full_like(original, 255)
    shifted[:, 1:] = original[:, :-1]

    first_hashes = _perceptual_hash_variants(original)
    second_hashes = _perceptual_hash_variants(shifted)

    assert first_hashes
    assert second_hashes
    assert set(first_hashes).intersection(second_hashes)

    entries = [
        {
            "crop_id": "crop-before-shift",
            "source_id": "source-a",
            "crop_phashes": first_hashes,
        },
        {
            "crop_id": "crop-after-shift",
            "source_id": "source-b",
            "crop_phashes": second_hashes,
        },
    ]
    groups = _connected_group_ids(entries)
    assert len(groups) == 1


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
    survivor["crop_phash"] = shared.get("crop_phash")
    survivor["crop_phashes"] = shared.get("crop_phashes")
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


def test_split_metadata_reports_achieved_ratios_and_large_group_imbalance(tmp_path: Path) -> None:
    csv_path = tmp_path / "imbalanced-labels.csv"
    rows: list[tuple[str, str, str]] = []
    # One large source group and five independent single-sample groups. The
    # connected groups must remain indivisible even though the resulting
    # distribution cannot approach the requested 80/10/10 proportions.
    for index in range(100):
        colour = (index, (index * 3) % 256, (index * 7) % 256)
        filename = f"large-{index}.png"
        Image.new("RGB", (12, 8), colour).save(tmp_path / filename)
        rows.append((filename, "large-source", str(1000 + index)))
    for index in range(5):
        filename = f"small-{index}.png"
        Image.new("RGB", (12, 8), (200 + index, 80 + index, 30 + index)).save(tmp_path / filename)
        rows.append((filename, f"small-source-{index}", str(2000 + index)))

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["image", "text", "source_id", "text_style", "verified"],
        )
        writer.writeheader()
        for filename, source_id, label in rows:
            writer.writerow({
                "image": filename,
                "text": label,
                "source_id": source_id,
                "text_style": "handwritten",
                "verified": "true",
            })

    dataset_dir = tmp_path / "imbalanced-dataset"
    import_crop_csv(csv_path, dataset_dir)
    split_data = create_grouped_splits(dataset_dir)

    total = sum(split_data["sample_counts"].values())
    assert split_data["achieved_ratios"] == {
        name: round(count / total, 6)
        for name, count in split_data["sample_counts"].items()
    }
    assert split_data["target_ratios"] == {"train": 0.8, "validation": 0.1, "test": 0.1}
    assert any("Achieved split ratios differ materially" in warning for warning in split_data["warnings"])
    assert validate_dataset(dataset_dir)["splits_present"] is True


def test_split_validation_rejects_achieved_ratios_that_do_not_match_assignments(tmp_path: Path) -> None:
    dataset_dir = _three_group_dataset(tmp_path)
    split_path = dataset_dir / "splits.json"
    split_data = json.loads(split_path.read_text(encoding="utf-8"))
    split_data["achieved_ratios"] = {"train": 0.8, "validation": 0.1, "test": 0.1}
    split_path.write_text(json.dumps(split_data), encoding="utf-8")

    with pytest.raises(ValueError, match="achieved_ratios do not match"):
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


def test_update_sample_cannot_promote_unverified_label(tmp_path: Path) -> None:
    csv_path = tmp_path / "labels.csv"
    crop = tmp_path / "crop.png"
    Image.new("RGB", (18, 12), "white").save(crop)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["image", "text", "source_id", "text_style", "verified"],
        )
        writer.writeheader()
        writer.writerow({
            "image": crop.name,
            "text": "4200 mm",
            "source_id": "sheet-A",
            "text_style": "handwritten",
            "verified": "true",
        })
    dataset = tmp_path / "dataset"
    import_crop_csv(csv_path, dataset)
    manifest_path = dataset / "manifest.jsonl"
    entries = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines()]
    entries[0]["verified"] = False
    manifest_path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in entries),
        encoding="utf-8",
    )
    before = manifest_path.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="explicitly verified"):
        update_crop_sample(
            dataset,
            entries[0]["crop_id"],
            text="4200 mm",
            source_id="sheet-A",
            verified=False,
            text_style="handwritten",
        )

    assert manifest_path.read_text(encoding="utf-8") == before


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
            verified=True,
            text_style="handwritten",
        )

    assert manifest_path.read_text(encoding="utf-8") == before
    assert validate_dataset(dataset)["samples"] == 2
