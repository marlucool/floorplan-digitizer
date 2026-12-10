"""Quality audit for Planline's handwritten dimension OCR datasets.

Run with: python -m planline.ocr_quality --dataset datasets/ocr/my-dataset
The audit is read-only and never changes labels, images, or split assignments.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from .dataset import SPLITS_NAME, _connected_group_ids, _dataset_mutation_lock, _read_manifest, _sha256_file, validate_dataset


def audit_dataset(dataset_dir: Path) -> dict[str, Any]:
    """Return a deterministic quality report from one locked dataset snapshot."""
    dataset_dir = dataset_dir.expanduser().resolve()
    with _dataset_mutation_lock(dataset_dir):
        return _audit_dataset_locked(dataset_dir)


def _audit_dataset_locked(dataset_dir: Path) -> dict[str, Any]:
    """Build the report while the caller holds the dataset mutation lock."""
    entries = _read_manifest(dataset_dir)
    warnings: list[dict[str, str]] = []
    notes: list[str] = []
    try:
        validation = validate_dataset(dataset_dir)
        dataset_valid = True
    except (OSError, ValueError) as exc:
        validation = {"error": str(exc)}
        dataset_valid = False
        warnings.append({"code": "dataset_validation_failed", "message": str(exc)})

    def warn(code: str, message: str) -> None:
        warnings.append({"code": code, "message": message})

    if not entries:
        warn("empty_dataset", "No labelled crops have been collected yet.")

    def crop_image_digest(item: dict[str, Any]) -> str:
        """Use stored content identity, or hash a safe image path for legacy v1 data."""
        digest = item.get("crop_sha256")
        if isinstance(digest, str) and len(digest) == 64 and all(
            character in "0123456789abcdef" for character in digest
        ):
            return digest
        crop_id = str(item.get("crop_id", "unknown"))
        image_rel = item.get("image_path")
        if not isinstance(image_rel, str) or not image_rel:
            return f"unavailable:{crop_id}"
        relative = PurePosixPath(image_rel)
        if relative.is_absolute() or ".." in relative.parts:
            return f"unsafe:{crop_id}"
        image_path = (dataset_dir / Path(*relative.parts)).resolve()
        if not image_path.is_relative_to(dataset_dir) or not image_path.is_file():
            return f"missing:{crop_id}"
        try:
            return _sha256_file(image_path)
        except OSError:
            return f"unreadable:{crop_id}"

    image_digest_by_crop_id = {
        str(item.get("crop_id", "")): crop_image_digest(item)
        for item in entries
    }
    labels = [item.get("text") if isinstance(item.get("text"), str) else "" for item in entries]
    styles = Counter(str(item.get("text_style", "unknown")) for item in entries)
    sources = Counter(str(item.get("source_id", "")) for item in entries if item.get("source_id"))
    writers = Counter(str(item.get("writer_id", "")) for item in entries if item.get("writer_id"))
    characters = Counter("".join(labels))
    image_labels: dict[str, set[str]] = defaultdict(set)
    image_ids: dict[str, list[str]] = defaultdict(list)
    for index, item in enumerate(entries):
        crop_id = str(item.get("crop_id", ""))
        digest = image_digest_by_crop_id.get(crop_id, f"unavailable:{crop_id}")
        image_labels[digest].add(labels[index])
        image_ids[digest].append(crop_id)

    exact_duplicate_images = sum(max(0, len(ids) - 1) for ids in image_ids.values())
    conflicting_duplicate_images = [
        digest for digest, values in image_labels.items() if digest and len(values) > 1
    ]
    if exact_duplicate_images:
        warn("duplicate_images", f"{exact_duplicate_images} repeated crop image(s) were found.")
    if conflicting_duplicate_images:
        warn(
            "conflicting_labels",
            f"{len(conflicting_duplicate_images)} identical crop image(s) have different transcriptions.",
        )

    for index, item in enumerate(entries):
        raw_label = item.get("text")
        text = labels[index]
        crop_id = str(item.get("crop_id", "unknown"))
        if not isinstance(raw_label, str):
            warn("invalid_label_type", f"Crop {crop_id} has a label that is not a string.")
        if not text:
            warn("blank_label", f"Crop {crop_id} has an empty label.")
        if text != text.strip():
            warn("outer_whitespace", f"Crop {crop_id} has leading or trailing whitespace.")
        if len(text) < 2:
            warn("very_short_label", f"Crop {crop_id} has a label shorter than two characters.")
        if len(text) > 32:
            warn("long_label", f"Crop {crop_id} is unusually long for one dimension string.")
        if any(char.isalpha() and not char.isascii() for char in text):
            warn("non_ascii_letter", f"Crop {crop_id} contains a non-ASCII letter; check OCR charset support.")

    if len(entries) < 30:
        warn("small_dataset", f"Only {len(entries)} crops are labelled; use this for workflow testing, not reliability claims.")
    if len(sources) < 3:
        warn("few_sources", f"Only {len(sources)} drawing source(s) are represented.")
    if len(writers) < 2:
        notes.append("Writer IDs are absent or represent fewer than two writers. Evaluation will not measure generalisation to unseen handwriting authors.")

    split_summary: dict[str, Any] = {"present": False, "counts": {}, "groups": {}}
    split_path = dataset_dir / SPLITS_NAME
    if split_path.is_file():
        try:
            split_data = json.loads(split_path.read_text(encoding="utf-8"))
            if not isinstance(split_data, dict):
                raise ValueError("Split file must contain a JSON object.")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            split_data = {}
            warn("invalid_splits_file", f"Could not read split assignments: {exc}")
        assignments = split_data.get("assignments", {})
        if not isinstance(assignments, dict):
            assignments = {}
            warn("invalid_splits_file", "Split assignments must be a JSON object.")
        split_summary = {
            "present": True,
            "counts": split_data.get("sample_counts", {}),
            "groups": split_data.get("group_counts", {}),
            "seed": split_data.get("seed"),
        }
        if set(assignments) != {str(item.get("crop_id")) for item in entries}:
            warn("stale_splits", "Split assignments do not cover exactly the current dataset samples.")
        test_entries = [
            item for item in entries
            if assignments.get(item.get("crop_id")) == "test"
        ]
        test_group_count = len(
            _connected_group_ids(test_entries, dataset_dir=dataset_dir)
        ) if test_entries else 0
        split_summary["test_independent_groups"] = test_group_count
        if test_entries and test_group_count < 3:
            warn(
                "few_test_groups",
                f"The held-out test split contains only {test_group_count} independent group(s); "
                "use this as a small-sample check, not evidence of generalisation.",
            )
        for key, label in (
            ("source_id", "source drawing"),
            ("writer_id", "writer"),
            ("__crop_image_digest__", "identical crop image"),
        ):
            owners: dict[str, set[str]] = defaultdict(set)
            for item in entries:
                value = (
                    image_digest_by_crop_id.get(str(item.get("crop_id", "")))
                    if key == "__crop_image_digest__"
                    else item.get(key)
                )
                split = assignments.get(item.get("crop_id"))
                if value and split:
                    owners[str(value)].add(str(split))
            leaking = [value for value, split_set in owners.items() if len(split_set) > 1]
            if leaking:
                warn(
                    "split_leakage",
                    f"{len(leaking)} {label} group(s) occur in more than one split.",
                )
        if not any(value == "test" for value in assignments.values()):
            warn("missing_test_split", "No held-out test samples are assigned.")
    else:
        warn("missing_splits", "No train/validation/test split plan exists yet.")

    if len(entries) and not any(item.get("verified") is True for item in entries):
        warn("no_verified_labels", "No samples are marked as verified.")

    report = {
        "schema": "planline-ocr-quality-report/v1",
        "dataset": dataset_dir.name,
        "valid": dataset_valid,
        "sample_count": len(entries),
        "verified_count": sum(item.get("verified") is True for item in entries),
        "source_count": len(sources),
        "writer_count": len(writers),
        "text_style_counts": dict(sorted(styles.items())),
        "label_length": {
            "minimum": min(map(len, labels), default=0),
            "maximum": max(map(len, labels), default=0),
            "average": round(sum(map(len, labels)) / len(labels), 2) if labels else 0,
        },
        "character_frequencies": dict(sorted(characters.items())),
        "duplicate_crop_count": exact_duplicate_images,
        "conflicting_duplicate_image_count": len(conflicting_duplicate_images),
        "splits": split_summary,
        "validation": validation,
        "warnings": warnings,
        "notes": notes,
        "ready_for_training": not warnings and len(entries) >= 30 and split_summary["present"],
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only quality audit for a Planline OCR crop dataset.")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="Optional JSON report path.")
    parser.add_argument("--fail-on-warnings", action="store_true", help="Exit with code 1 when any warnings are found.")
    args = parser.parse_args(argv)
    try:
        report = audit_dataset(args.dataset)
        rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"planline OCR quality: {exc}", file=sys.stderr)
        return 2
    return 1 if args.fail_on_warnings and report["warnings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
