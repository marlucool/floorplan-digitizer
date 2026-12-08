from __future__ import annotations

from pathlib import Path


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



def test_webview2_bootstrapper_requires_microsoft_authenticode_and_temp_cleanup() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    assert "VerifyMicrosoftAuthenticodeSignatureAsync(webViewInstaller, installDirectory)" in installer
    assert "Get-AuthenticodeSignature -LiteralPath" in installer
    assert "$signature.Status -ne 'Valid'" in installer
    assert "$signature.SignerCertificate.Subject -notlike '*O=Microsoft Corporation*'" in installer
    assert 'Path.GetTempPath(),\n            $"PlanlineSetup-{Environment.ProcessId}-{Guid.NewGuid():N}"' in installer
    assert "DeleteDirectoryIfExists(tempDirectory);" in installer
    assert "finally" in installer


def test_uninstaller_waits_for_its_process_and_checks_planline_is_closed() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    uninstall_start = installer.index("public static int Uninstall(string installDirectory)")
    uninstall_end = installer.index("\n    }\n}", uninstall_start)
    uninstall = installer[uninstall_start:uninstall_end]

    assert "SetupForm.IsPlanlineRunning(installDirectory)" in uninstall
    assert "Wait-Process -Id {Environment.ProcessId} -ErrorAction Stop" in uninstall
    assert "Start-Sleep -Seconds 2" not in uninstall
    assert "Remove-Item -LiteralPath {PsLiteral(installDirectory)} -Recurse -Force -ErrorAction Stop" in uninstall


def test_windows_installer_keeps_the_selected_torch_build_after_requirements_install() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    requirements = (root / "requirements.txt").read_text(encoding="utf-8")

    requirement_names = {
        line.partition("==")[0].partition(">=")[0].partition("<=")[0].strip().lower()
        for line in requirements.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert "torch" not in requirement_names
    assert "torchvision" not in requirement_names

    assert 'private const string TorchVersion = "2.10.0";' in installer
    assert 'private const string TorchvisionVersion = "0.25.0";' in installer
    assert '$"torch=={TorchVersion}"' in installer
    assert '$"torchvision=={TorchvisionVersion}"' in installer
    assert "VerifyTorchRuntimeAsync(" in installer
    assert "PLANLINE_TORCHVISION=" in installer
    assert "PLANLINE_CUDA_AVAILABLE=" in installer
    assert "PLANLINE_CUDA=12.6" in installer

    application_install = installer.index('"Installing Planline\'s application libraries…"')
    ocr_install = installer.index("InstallPaddleOcrAsync(")
    final_check = installer.index("await VerifyTorchRuntimeAsync(")
    assert application_install < ocr_install < final_check


def test_installer_reports_the_separate_ocr_accelerator() -> None:
    root = Path(__file__).resolve().parents[1]
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")

    assert "ocr_accelerator = ocrAccelerator" in installer
    assert "PaddleOCR runtime: {ocrAccelerator}" in installer
