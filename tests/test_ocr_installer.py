from __future__ import annotations

import re
from pathlib import Path


def test_development_opencv_matches_the_desktop_runtime() -> None:
    root = Path(__file__).resolve().parents[1]
    runtime = (root / "requirements.txt").read_text(encoding="utf-8")
    development = (root / "requirements-dev.txt").read_text(encoding="utf-8")

    runtime_pin = next(
        line.strip().split("==", 1)[1]
        for line in runtime.splitlines()
        if line.strip().startswith("opencv-python==")
    )
    development_pin = next(
        line.strip().split("==", 1)[1]
        for line in development.splitlines()
        if line.strip().startswith("opencv-python-headless==")
    )
    assert development_pin == runtime_pin


def test_windows_installer_provisions_a_verified_paddleocr_runtime() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    requirements = (root / "requirements-ocr-paddle.txt").read_text(encoding="utf-8")

    assert 'private const string PaddleVersion = "3.3.0";' in installer
    assert "PaddleGpuIndex" in installer
    assert "PaddleCpuIndex" in installer
    assert '"--extra-index-url", PaddleGpuIndex' in installer
    assert '"--extra-index-url", PaddleCpuIndex' in installer
    assert "InstallPaddleOcrAsync(" in installer
    assert "requestGpu: useGpu && !cpuFallback" in installer
    assert "capability > 75" in installer
    assert "paddlepaddle-gpu=={PaddleVersion}" in installer
    assert "paddlepaddle=={PaddleVersion}" in installer
    assert 'new[] { "-m", "pip", "check" }' in installer
    assert "paddle.utils.run_check()" in installer
    assert "PADDLE_OCR_READY=" in installer
    assert "paddleocr==3.7.0" in requirements


def test_paddleocr_training_source_matches_installed_runtime_version() -> None:
    from planline import ocr_training_assets

    root = Path(__file__).resolve().parents[1]
    requirements = (root / "requirements-ocr-paddle.txt").read_text(encoding="utf-8")
    runtime_version = next(
        line.strip().split("==", 1)[1]
        for line in requirements.splitlines()
        if line.strip().startswith("paddleocr==")
    )
    assert ocr_training_assets.PADDLEOCR_VERSION.removeprefix("v") == runtime_version
    assert ocr_training_assets.PADDLEOCR_COMMIT == "b03f46425e8ff4442b268ce449e3eef758146cd4"
    assert ocr_training_assets.PADDLEOCR_COMMIT in ocr_training_assets.SOURCE_URL


def test_canonical_version_drives_python_installer_and_release_tag() -> None:
    import planline

    root = Path(__file__).resolve().parents[1]
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert planline.__version__ == version

    csproj = (root / "packaging" / "windows" / "Planline.Setup.csproj").read_text(encoding="utf-8")
    program = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    workflow = (root / ".github" / "workflows" / "windows-installer.yml").read_text(encoding="utf-8")

    assert "ReadAllText('$(MSBuildProjectDirectory)/../../VERSION').Trim()" in csproj
    assert "<Version>0.1.2</Version>" not in csproj
    assert "Assembly.GetName().Version?.ToString(3)" in program
    assert 'internal const string Version = "0.1.2"' not in program
    assert 'tags:\n      - "planline-v*"' in workflow
    assert "release:\n    types:" not in workflow
    assert "[release v0.1.2]" not in workflow
    assert "refs/tags/planline-v" in workflow
    assert '$expectedTag = "planline-v$version"' in workflow
    assert 'tag_name: ${{ github.ref_name }}' in workflow


def test_installer_recovery_selftest_preserves_failure_diagnostic() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    start = installer.index("internal static int RunInstallRecoverySelfTests()")
    end = installer.index("\n    private static void DeleteDirectoryIfExists", start)
    method = installer[start:end]

    assert "catch (Exception exception)" in method
    assert "Console.Error.WriteLine(exception.ToString())" in method
    assert '"PlanlineRecoverySelfTest.failure.log"' in method
    assert "catch\n        {\n            return 1;" not in method


def test_release_publishing_action_is_pinned_to_an_immutable_commit() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "windows-installer.yml").read_text(encoding="utf-8")
    line = next(
        line.strip()
        for line in workflow.splitlines()
        if "uses: softprops/action-gh-release@" in line
    )
    revision = line.split("@", 1)[1].split(" ", 1)[0]
    assert len(revision) == 40
    assert all(character in "0123456789abcdef" for character in revision)


def test_installer_reports_the_separate_ocr_accelerator() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")

    assert "ocr_accelerator = ocrAccelerator" in installer
    assert "PaddleOCR runtime: {ocrAccelerator}" in installer
