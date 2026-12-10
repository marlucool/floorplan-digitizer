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


def test_exported_recognizer_smoke_test_uses_the_installed_paddleocr_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import builtins
    import sys
    import types

    import numpy as np

    from planline.ocr_training import _smoke_test_exported_recognizer

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    (inference_dir / "inference.pdiparams").write_bytes(b"weights")
    calls: list[tuple[str, object]] = []

    class FakeTextRecognition:
        def __init__(self, *, model_name: str, model_dir: str, device: str) -> None:
            calls.append(("init", {
                "model_name": model_name,
                "model_dir": model_dir,
                "device": device,
            }))

        def predict(self, *, input: np.ndarray, batch_size: int):
            calls.append(("predict", {
                "shape": input.shape,
                "dtype": input.dtype,
                "batch_size": batch_size,
            }))
            return [object()]

    fake_paddleocr = types.ModuleType("paddleocr")
    fake_paddleocr.TextRecognition = FakeTextRecognition
    monkeypatch.setitem(sys.modules, "paddleocr", fake_paddleocr)
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    imported: list[str] = []
    original_import = builtins.__import__

    def recording_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in {"torch", "paddleocr"}:
            imported.append(name)
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", recording_import)

    _smoke_test_exported_recognizer(inference_dir, "server", use_gpu=False)

    assert imported[:2] == ["torch", "paddleocr"]
    assert calls == [
        ("init", {
            "model_name": "PP-OCRv5_server_rec",
            "model_dir": str(inference_dir.resolve()),
            "device": "cpu",
        }),
        ("predict", {
            "shape": (48, 320, 3),
            "dtype": np.uint8,
            "batch_size": 1,
        }),
    ]


def test_exported_recognizer_smoke_test_rejects_missing_weights(tmp_path: Path) -> None:
    from planline.ocr_training import _smoke_test_exported_recognizer

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    (inference_dir / "inference.pdiparams").write_bytes(b"")

    with pytest.raises(ValueError, match="non-empty inference parameter"):
        _smoke_test_exported_recognizer(inference_dir, "mobile", use_gpu=False)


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

def test_benchmark_job_rejects_unregistered_base_model_before_dataset_access(tmp_path: Path) -> None:
    from planline.ocr_training import start_benchmark_job

    with pytest.raises(ValueError, match="PP-OCRv5_mobile_rec or PP-OCRv5_server_rec"):
        start_benchmark_job(
            tmp_path / "does-not-exist",
            model="untrusted-model-name",
            device="cpu",
        )


def test_cancel_terminates_child_processes_that_inherit_stdout_pipe(tmp_path: Path) -> None:
    import os
    import sys
    import threading
    import time
    import uuid

    if os.name == "nt" or not Path("/proc").is_dir():
        pytest.skip("This regression test uses Linux process-group and /proc semantics.")

    from planline import ocr_training

    job_id = uuid.uuid4().hex[:12]
    cancel_event = threading.Event()
    child_pid_path = tmp_path / "child.pid"
    child_code = "import time; time.sleep(30)"
    parent_code = (
        "import pathlib, subprocess, sys, time; "
        f"child = subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        f"pathlib.Path({str(child_pid_path)!r}).write_text(str(child.pid)); "
        "time.sleep(30)"
    )
    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "cancel_event": cancel_event,
            "_log_lines": [],
        }

    runner = threading.Thread(
        target=lambda: ocr_training._run_process(
            job_id, [sys.executable, "-c", parent_code], tmp_path, "process-tree-test"
        ),
        daemon=True,
    )
    runner.start()
    process = None
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not child_pid_path.exists():
            time.sleep(0.02)
        assert child_pid_path.exists(), "The descendant process did not start."
        with ocr_training._JOB_LOCK:
            process = ocr_training._PROCESSES.get(job_id)
        assert process is not None

        cancel_event.set()
        runner.join(timeout=7)
        assert not runner.is_alive(), "The inherited stdout handle kept the OCR job alive after cancellation."
        child_pid = int(child_pid_path.read_text(encoding="utf-8"))
        for _ in range(40):
            stat_path = Path(f"/proc/{child_pid}/stat")
            if not stat_path.exists():
                break
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break
            if stat_path.read_text(encoding="utf-8").split()[2] == "Z":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("The OCR subprocess descendant remained alive after cancellation.")
    finally:
        if process is not None:
            try:
                os.killpg(process.pid, 9)
            except ProcessLookupError:
                pass
        runner.join(timeout=5)
        with ocr_training._JOB_LOCK:
            ocr_training._PROCESSES.pop(job_id, None)
            ocr_training._JOBS.pop(job_id, None)


def test_training_job_cancelled_during_smoke_test_is_not_reported_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import uuid

    from planline import ocr_training

    job_id = uuid.uuid4().hex[:12]
    cancel_event = threading.Event()
    state_path = tmp_path / "job.json"
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    (checkpoints / "best_accuracy.pdparams").write_bytes(b"checkpoint")
    inference = tmp_path / "inference"
    inference.mkdir()
    (inference / "inference.pdiparams").write_bytes(b"inference-weights")

    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "cancel_event": cancel_event,
            "model_variant": "mobile",
            "output_dir": str(tmp_path),
            "_state_path": str(state_path),
            "_log_lines": [],
        }

    monkeypatch.setattr(ocr_training, "_run_process", lambda *_args, **_kwargs: 0)

    def cancel_during_smoke_test(*_args, **_kwargs) -> None:
        cancel_event.set()

    monkeypatch.setattr(ocr_training, "_smoke_test_exported_recognizer", cancel_during_smoke_test)
    try:
        ocr_training._training_worker(
            job_id,
            [],
            tmp_path,
            tmp_path / "config.yml",
            checkpoints,
            False,
        )
        job = ocr_training.get_job(job_id)
        assert job is not None
        assert job["status"] == "cancelled"
        assert job.get("model_dir") is None
        assert job["checkpoint"] == str(checkpoints / "best_accuracy.pdparams")
    finally:
        with ocr_training._JOB_LOCK:
            ocr_training._JOBS.pop(job_id, None)


def test_finish_respects_cancellation_requested_before_terminal_commit(
    tmp_path: Path
) -> None:
    import threading
    import uuid

    from planline import ocr_training

    job_id = uuid.uuid4().hex[:12]
    cancel_event = threading.Event()
    cancel_event.set()
    state_path = tmp_path / "job.json"
    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "cancel_event": cancel_event,
            "_state_path": str(state_path),
            "_log_lines": [],
        }
    try:
        ocr_training._finish(job_id, "completed", model_dir="should-not-publish")
        job = ocr_training.get_job(job_id)
        assert job is not None
        assert job["status"] == "cancelled"
        assert job.get("model_dir") is None
    finally:
        with ocr_training._JOB_LOCK:
            ocr_training._JOBS.pop(job_id, None)


def test_job_state_persistence_uses_atomic_unique_temporary_file(tmp_path: Path) -> None:
    import json
    import threading
    import uuid

    from planline import ocr_training

    job_id = uuid.uuid4().hex[:12]
    state_path = tmp_path / "job.json"
    with ocr_training._JOB_LOCK:
        ocr_training._JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "cancel_event": threading.Event(),
            "_state_path": str(state_path),
            "_log_lines": ["line one", "line two"],
        }
        try:
            ocr_training._persist_job_locked(ocr_training._JOBS[job_id])
            assert json.loads(state_path.read_text(encoding="utf-8"))["logs"] == "line one" + chr(10) + "line two"
            assert list(tmp_path.glob("*.tmp")) == []
        finally:
            ocr_training._JOBS.pop(job_id, None)


def test_exported_inference_scan_ignores_weight_file_removed_mid_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from planline.ocr_training import _has_exported_inference_weights

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    disappearing = inference_dir / "first.pdiparams"
    valid = inference_dir / "second.pdiparams"
    disappearing.write_bytes(b"weights")
    valid.write_bytes(b"weights")

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == disappearing:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    assert _has_exported_inference_weights(inference_dir) is True


def test_exported_inference_scan_returns_false_when_all_weight_files_disappear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from planline.ocr_training import _has_exported_inference_weights

    inference_dir = tmp_path / "inference"
    inference_dir.mkdir()
    disappearing = inference_dir / "first.pdiparams"
    disappearing.write_bytes(b"weights")

    original_stat = Path.stat

    def disappearing_stat(path: Path, *args, **kwargs):
        if path == disappearing:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", disappearing_stat)
    assert _has_exported_inference_weights(inference_dir) is False


def test_persisted_job_history_is_restored_in_a_single_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import uuid

    from planline import ocr_training

    data_root = tmp_path / "user-data"
    ocr_root = data_root / "ocr"
    monkeypatch.setenv("PLANLINE_DATA_DIR", str(data_root))
    monkeypatch.setattr(ocr_training, "_PERSISTED_JOBS_RESTORED", False)
    job_ids = [uuid.uuid4().hex[:12], uuid.uuid4().hex[:12]]

    for index, job_id in enumerate(job_ids):
        state_path = (
            ocr_root / f"dataset-{index}" / "training_runs" / job_id / "job.json"
        )
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({
            "job_id": job_id,
            "kind": "training",
            "status": "completed",
            "created_at": f"2026-12-0{index + 1}T00:00:00+00:00",
            "logs": f"job {index}",
            "output_dir": str(state_path.parent),
        }), encoding="utf-8")

    def unexpected_individual_rescan(_job_id: str):
        raise AssertionError("Bulk job restoration must not rescan the tree per job.")

    monkeypatch.setattr(ocr_training, "_restore_job", unexpected_individual_rescan)
    with ocr_training._JOB_LOCK:
        previous_jobs = dict(ocr_training._JOBS)
        ocr_training._JOBS.clear()

    try:
        jobs, total = ocr_training.list_jobs_page(limit=100, offset=0)
        assert total == 2
        assert {job["job_id"] for job in jobs} == set(job_ids)
        assert all(job["status"] == "completed" for job in jobs)
    finally:
        with ocr_training._JOB_LOCK:
            ocr_training._JOBS.clear()
            ocr_training._JOBS.update(previous_jobs)


def test_persisted_job_history_is_not_rescanned_after_initial_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import uuid

    from planline import ocr_training

    data_root = tmp_path / "user-data"
    ocr_root = data_root / "ocr"
    monkeypatch.setenv("PLANLINE_DATA_DIR", str(data_root))
    monkeypatch.setattr(ocr_training, "_PERSISTED_JOBS_RESTORED", False)

    first_id = uuid.uuid4().hex[:12]
    first_path = ocr_root / "dataset" / "training_runs" / first_id / "job.json"
    first_path.parent.mkdir(parents=True)
    first_path.write_text(json.dumps({
        "job_id": first_id,
        "kind": "training",
        "status": "completed",
        "created_at": "2026-12-01T00:00:00+00:00",
        "logs": "first job",
    }), encoding="utf-8")

    late_id = uuid.uuid4().hex[:12]
    late_path = ocr_root / "dataset" / "training_runs" / late_id / "job.json"

    with ocr_training._JOB_LOCK:
        previous_jobs = dict(ocr_training._JOBS)
        ocr_training._JOBS.clear()

    try:
        jobs, total = ocr_training.list_jobs_page(limit=100, offset=0)
        assert total == 1
        late_path.parent.mkdir(parents=True)
        late_path.write_text(json.dumps({
            "job_id": late_id,
            "kind": "training",
            "status": "completed",
            "created_at": "2026-12-02T00:00:00+00:00",
            "logs": "late job",
        }), encoding="utf-8")

        jobs, total = ocr_training.list_jobs_page(limit=100, offset=0)
        assert total == 1
        assert [job["job_id"] for job in jobs] == [first_id]
    finally:
        with ocr_training._JOB_LOCK:
            ocr_training._JOBS.clear()
            ocr_training._JOBS.update(previous_jobs)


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
