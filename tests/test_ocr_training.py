from __future__ import annotations

from pathlib import Path

import pytest

from planline.ocr_training import build_training_command


def test_build_training_command_overrides_data_checkpoint_and_small_batch(tmp_path: Path) -> None:
    source = tmp_path / "PaddleOCR"
    (source / "tools").mkdir(parents=True)
    (source / "tools" / "train.py").write_text("# training entrypoint")
    config = source / "configs" / "rec.yml"
    config.parent.mkdir(parents=True)
    config.write_text("Global: {}")
    checkpoint = tmp_path / "mobile.pdparams"
    checkpoint.write_bytes(b"test")
    data = tmp_path / "train data"
    data.mkdir()
    (data / "train_list.txt").write_text("images/a.png\t4200\n")
    (data / "val_list.txt").write_text("images/b.png\t3000\n")

    command = build_training_command(
        source, config, checkpoint, data, tmp_path / "output",
        epochs=12, batch_size=4, use_gpu=True,
    )

    assert command[1] == str((source / "tools" / "train.py").resolve())
    assert "Global.epoch_num=12" in command
    assert "Train.sampler.first_bs=4" in command
    assert any(item.startswith("Train.dataset.data_dir=") and "train data" in item for item in command)
    assert any(item.startswith("Global.pretrained_model=") and "mobile.pdparams" in item for item in command)


def test_build_training_command_rejects_unsafe_settings(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="epochs"):
        build_training_command(tmp_path, tmp_path / "config", tmp_path / "weights", tmp_path, tmp_path, epochs=0)
    with pytest.raises(ValueError, match="batch_size"):
        build_training_command(tmp_path, tmp_path / "config", tmp_path / "weights", tmp_path, tmp_path, batch_size=3)



def test_quiet_training_process_is_cancelled_without_waiting_for_output(tmp_path: Path) -> None:
    """Cancellation must work even when the child process never writes to stdout."""
    import sys
    import threading
    import time
    import uuid

    from planline import ocr_training

    job_id = uuid.uuid4().hex
    cancel_event = threading.Event()
    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "cancel_event": cancel_event,
            "_log_lines": [],
        }

    result: dict[str, int] = {}
    runner = threading.Thread(
        target=lambda: result.setdefault(
            "return_code",
            ocr_training._run_process(
                job_id,
                [sys.executable, "-c", "import time; time.sleep(30)"],
                tmp_path,
                "quiet-process-test",
            ),
        ),
        daemon=True,
    )
    runner.start()

    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with ocr_training._JOB_LOCK:
                process_started = job_id in ocr_training._PROCESSES
            if process_started:
                break
            time.sleep(0.01)
        assert process_started, "The child process did not start."

        cancel_event.set()
        runner.join(timeout=5)
        assert not runner.is_alive(), "Cancellation waited for output from a silent process."
        assert result["return_code"] != 0
        with ocr_training._JOB_LOCK:
            assert job_id not in ocr_training._PROCESSES
    finally:
        with ocr_training._JOB_LOCK:
            process = ocr_training._PROCESSES.get(job_id)
        if process is not None and process.poll() is None:
            process.kill()
        runner.join(timeout=5)
        with ocr_training._JOB_LOCK:
            ocr_training._PROCESSES.pop(job_id, None)
            ocr_training._JOBS.pop(job_id, None)



@pytest.mark.parametrize(
    "split_payload",
    ["[]", '{"assignments": []}', '{"assignments": null}'],
)
def test_start_training_rejects_malformed_split_metadata(
    tmp_path: Path, split_payload: str
) -> None:
    from planline.ocr_training import MODEL_CONFIGS, start_training_job

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "splits.json").write_text(split_payload, encoding="utf-8")

    source = tmp_path / "PaddleOCR"
    (source / "tools").mkdir(parents=True)
    (source / "tools" / "train.py").write_text("# training entrypoint", encoding="utf-8")
    config = source / MODEL_CONFIGS["mobile"]
    config.parent.mkdir(parents=True)
    config.write_text("Global: {}", encoding="utf-8")
    checkpoint = tmp_path / "mobile.pdparams"
    checkpoint.write_bytes(b"checkpoint")

    with pytest.raises(ValueError, match="split plan|Split plan"):
        start_training_job(dataset, source, checkpoint)


@pytest.mark.parametrize(
    "split_payload",
    [
        "{",
        "[]",
        '{"assignments": []}',
        '{"assignments": null}',
    ],
)
def test_start_benchmark_rejects_malformed_split_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, split_payload: str
) -> None:
    from planline import dataset as dataset_module
    from planline.ocr_training import start_benchmark_job

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "splits.json").write_text(split_payload, encoding="utf-8")
    monkeypatch.setattr(dataset_module, "validate_dataset", lambda _path: {})

    with pytest.raises(ValueError, match="split plan|Split plan"):
        start_benchmark_job(dataset)


def test_exported_inference_model_scan_ignores_parameter_file_removed_mid_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from planline.ocr_training import _has_exported_inference_weights

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    disappearing = inference_dir / "first.pdiparams"
    disappearing.write_bytes(b"model")
    valid = inference_dir / "second.pdiparams"
    valid.write_bytes(b"model")

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == disappearing:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    assert _has_exported_inference_weights(inference_dir) is True


def test_exported_inference_model_scan_returns_false_when_candidate_disappears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from planline.ocr_training import _has_exported_inference_weights

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    disappearing = inference_dir / "first.pdiparams"
    disappearing.write_bytes(b"model")

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == disappearing:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    assert _has_exported_inference_weights(inference_dir) is False


def test_exported_inference_model_requires_nonempty_parameter_file(tmp_path: Path) -> None:
    from planline.ocr_training import _has_exported_inference_weights

    inference_dir = tmp_path / "inference"
    assert not _has_exported_inference_weights(inference_dir)

    inference_dir.mkdir()
    weights = inference_dir / "inference.pdiparams"
    weights.write_bytes(b"")
    assert not _has_exported_inference_weights(inference_dir)

    weights.write_bytes(b"model-weights")
    assert _has_exported_inference_weights(inference_dir)

def test_persisted_running_job_is_restored_as_interrupted_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import threading

    from planline import ocr_training

    data_root = tmp_path / "user-data"
    monkeypatch.setenv("PLANLINE_DATA_DIR", str(data_root))
    job_id = "0123456789ab"
    state_dir = data_root / "ocr" / "handwriting" / "training_runs" / job_id
    state_dir.mkdir(parents=True)
    state_path = state_dir / "job.json"
    job = {
        "job_id": job_id,
        "kind": "training",
        "status": "running",
        "created_at": "2026-11-27T00:00:00+00:00",
        "current_step": "fine-tuning",
        "output_dir": str(state_dir),
        "_state_path": str(state_path),
        "_log_lines": ["training started", "epoch 1/10"],
        "cancel_event": threading.Event(),
    }

    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = job
        ocr_training._persist_job_locked(job)
        ocr_training._JOBS.pop(job_id)

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["status"] == "running"
    assert persisted["logs"].splitlines() == ["training started", "epoch 1/10"]

    restored = ocr_training.get_job(job_id)
    assert restored is not None
    assert restored["status"] == "interrupted"
    assert restored["current_step"] == "interrupted"
    assert "application restarted" in restored["error"]
    assert restored["logs"].splitlines() == ["training started", "epoch 1/10"]
    assert json.loads(state_path.read_text(encoding="utf-8"))["status"] == "interrupted"


def test_managed_training_worker_holds_asset_usage_lock_and_reverifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    from planline import ocr_training
    from planline.ocr_training_assets import _ASSET_USE_LOCK

    calls: list[tuple[str, bool]] = []

    def probe_lock_from_another_thread() -> bool:
        acquired = _ASSET_USE_LOCK.acquire(blocking=False)
        if acquired:
            _ASSET_USE_LOCK.release()
        return acquired

    def fake_ensure(model_variant: str):
        assert model_variant == "mobile"
        unlocked = threading.Thread(
            target=lambda: calls.append(("ensure_probe", probe_lock_from_another_thread()))
        )
        unlocked.start()
        unlocked.join(timeout=1)
        assert not unlocked.is_alive()
        assert calls[-1] == ("ensure_probe", False)
        calls.append(("ensure", True))
        return {
            "paddleocr_dir": "/managed/PaddleOCR",
            "pretrained_model": "/managed/mobile.pdparams",
        }

    def fake_worker(*_args) -> None:
        unlocked = threading.Thread(
            target=lambda: calls.append(("worker_probe", probe_lock_from_another_thread()))
        )
        unlocked.start()
        unlocked.join(timeout=1)
        assert not unlocked.is_alive()
        assert calls[-1] == ("worker_probe", False)
        calls.append(("worker", True))

    monkeypatch.setattr(ocr_training, "ensure_training_assets", fake_ensure)
    monkeypatch.setattr(ocr_training, "_training_worker", fake_worker)

    ocr_training._training_worker_with_asset_lock(
        "job-id",
        ["python", "train.py"],
        Path("/managed/PaddleOCR"),
        Path("/managed/mobile.pdparams"),
        Path("/managed/PaddleOCR/config.yml"),
        Path("/dataset/training_runs/job/checkpoints"),
        False,
        "mobile",
        True,
    )

    assert [name for name, _locked in calls if name in {"ensure", "worker"}] == [
        "ensure",
        "worker",
    ]
    assert calls == [
        ("ensure_probe", False),
        ("ensure", True),
        ("worker_probe", False),
        ("worker", True),
    ]

def test_managed_training_worker_can_cancel_while_waiting_for_asset_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time

    from planline import ocr_training
    from planline.ocr_training_assets import _ASSET_USE_LOCK

    job_id = "cancel-waiting-managed-job"
    cancel_event = threading.Event()
    _ASSET_USE_LOCK.acquire()
    ocr_training._JOBS[job_id] = {"cancel_event": cancel_event}
    waiting = threading.Event()
    finished: list[tuple[str, str]] = []
    original_lock = ocr_training.training_assets_usage_lock

    def observed_lock(event=None):
        waiting.set()
        return original_lock(event, poll_interval=0.02)

    monkeypatch.setattr(ocr_training, "training_assets_usage_lock", observed_lock)
    monkeypatch.setattr(
        ocr_training,
        "ensure_training_assets",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("Cancelled queued jobs must not verify or provision assets.")
        ),
    )
    monkeypatch.setattr(
        ocr_training,
        "_finish",
        lambda identifier, status, **_fields: finished.append((identifier, status)),
    )

    def run_worker() -> None:
        ocr_training._training_worker_with_asset_lock(
            job_id,
            ["python", "train.py"],
            Path("/managed/PaddleOCR"),
            Path("/managed/mobile.pdparams"),
            Path("/managed/PaddleOCR/config.yml"),
            Path("/dataset/training_runs/job/checkpoints"),
            False,
            "mobile",
            True,
        )

    worker = threading.Thread(target=run_worker)
    try:
        worker.start()
        assert waiting.wait(timeout=1.0)
        cancel_event.set()
        worker.join(timeout=0.75)
        assert not worker.is_alive(), "Cancelled job remained blocked on the asset-use lock."
        assert finished == [(job_id, "cancelled")]
    finally:
        cancel_event.set()
        _ASSET_USE_LOCK.release()
        ocr_training._JOBS.pop(job_id, None)
        if worker.is_alive():
            worker.join(timeout=1.0)
