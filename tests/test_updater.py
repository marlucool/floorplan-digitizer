from __future__ import annotations

import json
from pathlib import Path

import pytest

from planline import updater


def release(version: str = "0.1.4") -> dict:
    base = "https://github.com/marlucool/floorplan-digitizer/releases/download/planline-v" + version
    return {
        "tag_name": "planline-v" + version,
        "draft": False,
        "prerelease": False,
        "html_url": "https://github.com/marlucool/floorplan-digitizer/releases/tag/planline-v" + version,
        "published_at": "2026-11-25T00:00:00Z",
        "body": "Update notes",
        "assets": [
            {"name": "Planline-Setup.exe", "browser_download_url": base + "/Planline-Setup.exe", "size": 12_000_000},
            {"name": "checksums.txt", "browser_download_url": base + "/checksums.txt", "size": 100},
        ],
    }


def test_application_version_matches_windows_installer_version() -> None:
    root = Path(__file__).resolve().parents[1]
    project = (root / "packaging" / "windows" / "Planline.Setup.csproj").read_text(encoding="utf-8")
    assert f"<Version>{updater.__version__}</Version>" in project
    installer = (root / "packaging" / "windows" / "Program.cs").read_text(encoding="utf-8")
    assert f'internal const string Version = "{updater.__version__}";' in installer


def test_release_check_detects_newer_verified_installer(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(release()).encode("utf-8")
    monkeypatch.setattr(updater, "_read_url", lambda _url, **_kwargs: payload)
    result = updater.fetch_latest_release()
    assert result["status"] == "update_available"
    assert result["current_version"] == updater.__version__
    assert result["latest_version"] == "0.1.4"
    assert result["install_available"] is True
    assert result["release_notes"] == "Update notes"


def test_release_check_does_not_offer_same_or_older_version(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(release(updater.__version__)).encode("utf-8")
    monkeypatch.setattr(updater, "_read_url", lambda _url, **_kwargs: payload)
    assert updater.fetch_latest_release()["status"] == "up_to_date"


def test_release_without_checksum_asset_cannot_be_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    data = release()
    data["assets"] = data["assets"][:1]
    payload = json.dumps(data).encode("utf-8")
    monkeypatch.setattr(updater, "_read_url", lambda _url, **_kwargs: payload)
    result = updater.fetch_latest_release()
    assert result["update_available"] is True
    assert result["install_available"] is False


def test_no_release_is_a_non_error_settings_state(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_url: str, **_kwargs: object) -> bytes:
        raise updater.UpdateError("No stable Planline release has been published yet.")
    monkeypatch.setattr(updater, "_read_url", missing)
    result = updater.check_for_updates()
    assert result["status"] == "no_release"
    assert result["update_available"] is False


def test_checksum_parser_requires_the_exact_installer_filename() -> None:
    digest = "a" * 64
    assert updater._checksum_for_installer(f"{digest}  Planline-Setup.exe\n".encode()) == digest
    with pytest.raises(updater.UpdateError):
        updater._checksum_for_installer(f"{digest}  other.exe\n".encode())


def test_asset_url_is_limited_to_this_repository_release_downloads() -> None:
    assert updater._is_release_asset_url(
        "https://github.com/marlucool/floorplan-digitizer/releases/download/planline-v0.1.2/Planline-Setup.exe"
    )
    assert not updater._is_release_asset_url("https://example.com/Planline-Setup.exe")
    assert not updater._is_release_asset_url(
        "https://github.com/other/repository/releases/download/planline-v0.1.2/Planline-Setup.exe"
    )


def test_update_script_waits_for_app_and_uses_escaped_paths(tmp_path: Path) -> None:
    script = updater._build_update_script(
        tmp_path / "Planline-Setup.exe",
        r"C:\Users\Test O'Brien\AppData\Local\Programs\Planline",
        1234,
    )
    assert "$planlineParentPid = 1234" in script
    assert "Wait-Process -Id $planlineParentPid" in script
    assert "O''Brien" in script
    assert "--update-install" in script



def test_installer_download_uses_unique_temporary_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    payload = b"Planline installer payload" * 50000
    destination = tmp_path / "Planline-Setup.exe"
    temporary_sources: list[Path] = []
    original_replace = updater.os.replace

    class FakeResponse:
        status = 200
        headers = {"Content-Length": str(len(payload))}

        def __init__(self) -> None:
            self.remaining = payload

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, size: int) -> bytes:
            chunk, self.remaining = self.remaining[:size], self.remaining[size:]
            return chunk

    def record_replace(source, target) -> None:
        temporary_sources.append(Path(source))
        original_replace(source, target)

    monkeypatch.setattr(
        updater.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )
    monkeypatch.setattr(updater.os, "replace", record_replace)

    expected = hashlib.sha256(payload).hexdigest()
    download_url = (
        "https://github.com/marlucool/floorplan-digitizer/releases/download/"
        "planline-v0.1.3/Planline-Setup.exe"
    )
    assert updater._download_asset(download_url, destination) == expected
    assert updater._download_asset(download_url, destination) == expected

    assert len(temporary_sources) == 2
    assert temporary_sources[0] != temporary_sources[1]
    assert all(not path.exists() for path in temporary_sources)
    assert destination.read_bytes() == payload

def test_release_metadata_parser_rejects_invalid_utf8_and_non_object_payloads() -> None:
    for payload in (b"\\xff", b"[]", b"null"):
        with pytest.raises(updater.UpdateError, match="invalid release metadata"):
            updater._parse_release_metadata(payload)


def test_release_page_url_is_pinned_to_planline_github_releases() -> None:
    expected = "https://github.com/marlucool/floorplan-digitizer/releases"
    assert updater._safe_release_page_url(
        "https://github.com/marlucool/floorplan-digitizer/releases/tag/planline-v0.1.4"
    ).endswith("/releases/tag/planline-v0.1.4")
    for supplied in (
        "https://evil.example/release",
        "http://github.com/marlucool/floorplan-digitizer/releases/tag/x",
        "https://github.com.evil.example/marlucool/floorplan-digitizer/releases/tag/x",
        "https://github.com/marlucool/floorplan-digitizer/releases/tag/x?redirect=https://evil.example",
        "javascript:alert(1)",
    ):
        assert updater._safe_release_page_url(supplied) == expected


def test_read_url_rejects_invalid_negative_and_oversized_content_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        def __init__(self, length: str) -> None:
            self.headers = {"Content-Length": length}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size: int) -> bytes:
            raise AssertionError("The body should not be read after an invalid length.")

    for length in ("not-a-number", "-1"):
        monkeypatch.setattr(
            updater.urllib.request,
            "urlopen",
            lambda *_args, _length=length, **_kwargs: FakeResponse(_length),
        )
        with pytest.raises(updater.UpdateError, match="invalid Content-Length"):
            updater._read_url("https://api.github.com/example", limit=10)

    monkeypatch.setattr(
        updater.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse("11"),
    )
    with pytest.raises(updater.UpdateError, match="larger than expected"):
        updater._read_url("https://api.github.com/example", limit=10)


def test_checksum_parser_rejects_duplicate_entries_and_invalid_utf8() -> None:
    digest = "b" * 64
    duplicate = (
        f"{digest}  Planline-Setup.exe\\n"
        f"{digest}  Planline-Setup.exe\\n"
    ).encode("utf-8")
    with pytest.raises(updater.UpdateError, match="exactly one"):
        updater._checksum_for_installer(duplicate)
    with pytest.raises(updater.UpdateError, match="not valid UTF-8"):
        updater._checksum_for_installer(b"\\xff")


def test_installer_download_rejects_malformed_content_length_and_cleans_temporary_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        headers = {"Content-Length": "NaN"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size: int) -> bytes:
            raise AssertionError("Installer body must not be read.")

    monkeypatch.setattr(
        updater.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )
    destination = tmp_path / "Planline-Setup.exe"
    with pytest.raises(updater.UpdateError, match="invalid Content-Length"):
        updater._download_asset(
            "https://github.com/marlucool/floorplan-digitizer/releases/download/"
            "planline-v0.1.4/Planline-Setup.exe",
            destination,
        )
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_update_installation_uses_a_single_release_metadata_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release_payload = json.dumps(release("99.0.0")).encode("utf-8")
    checksum = "c" * 64
    release_fetches = 0
    download_urls: list[str] = []
    launches: list[list[str]] = []

    def read_url(url: str, **_kwargs: object) -> bytes:
        nonlocal release_fetches
        if url == updater.RELEASES_API:
            release_fetches += 1
            return release_payload
        if url.endswith("/checksums.txt"):
            return f"{checksum}  Planline-Setup.exe\\n".encode("utf-8")
        raise AssertionError(f"Unexpected update URL: {url}")

    monkeypatch.setattr(updater, "_read_url", read_url)
    monkeypatch.setattr(
        updater,
        "_download_asset",
        lambda url, _destination: download_urls.append(url) or checksum,
    )
    monkeypatch.setattr(updater.os, "name", "nt")
    monkeypatch.setenv("PLANLINE_INSTALL_DIR", str(tmp_path / "installed"))
    monkeypatch.setenv("PLANLINE_LAUNCHER_PID", "1234")
    monkeypatch.setenv("PLANLINE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SystemRoot", str(tmp_path / "windows"))
    monkeypatch.setattr(updater.Path, "is_file", lambda path: path.name == "powershell.exe")
    monkeypatch.setattr(updater.subprocess, "DETACHED_PROCESS", 0, raising=False)
    monkeypatch.setattr(updater.subprocess, "CREATE_NEW_PROCESS_GROUP", 0, raising=False)
    monkeypatch.setattr(
        updater.subprocess,
        "Popen",
        lambda args, **_kwargs: launches.append(args),
    )

    result = updater.stage_and_launch_update()

    assert result["version"] == "99.0.0"
    assert release_fetches == 1
    assert len(download_urls) == 1
    assert "/planline-v99.0.0/" in download_urls[0]
    assert len(launches) == 1

