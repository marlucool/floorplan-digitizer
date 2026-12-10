from __future__ import annotations

from fastapi.testclient import TestClient

from planline import api


def geometry_payload() -> dict[str, object]:
    return {
        "source_width": 100,
        "source_height": 100,
        "segments": [
            {
                "id": "wall-001",
                "start_px": {"x": 10, "y": 10},
                "end_px": {"x": 90, "y": 10},
            }
        ],
    }


class FakeODAFileConverter:
    class ODAFCNotInstalledError(Exception):
        pass

    @staticmethod
    def is_installed() -> bool:
        return True

    @staticmethod
    def convert(
        source_path,
        target_path,
        *,
        version: str,
        audit: bool,
        replace: bool,
    ) -> None:
        assert source_path.is_file()
        assert source_path.suffix == ".dxf"
        assert source_path.read_bytes() == b"test-dxf-content"
        assert target_path.suffix == ".dwg"
        assert version == "R2018"
        assert audit is True
        assert replace is True
        target_path.write_bytes(b"AC1032\\nTEST-DWG-CONTENT")


def test_dwg_capability_reports_converter_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(api, "odafc", None)

    response = TestClient(api.app).get("/api/dwg-capability")

    assert response.status_code == 200
    assert response.json()["available"] is False
    assert "DXF export remains available" in response.json()["message"]


def test_dwg_export_converts_the_reviewed_dxf_payload(monkeypatch) -> None:
    monkeypatch.setattr(api, "odafc", FakeODAFileConverter)
    monkeypatch.setattr(
        api,
        "export_manual_geometry_dxf",
        lambda request: b"test-dxf-content",
    )

    response = TestClient(api.app).post(
        "/api/export-dwg",
        json=geometry_payload(),
    )

    assert response.status_code == 200
    assert response.content == b"AC1032\\nTEST-DWG-CONTENT"
    assert response.headers["content-type"] == "application/acad"
    assert response.headers["content-disposition"] == (
        'attachment; filename="planline-reviewed-drawing.dwg"'
    )


def test_dwg_export_explains_when_converter_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(api, "odafc", None)

    response = TestClient(api.app).post(
        "/api/export-dwg",
        json=geometry_payload(),
    )

    assert response.status_code == 503
    assert "ODA File Converter is not installed" in response.json()["detail"]


def test_dwg_export_preserves_http_exceptions_from_export(monkeypatch) -> None:
    monkeypatch.setattr(api, "odafc", FakeODAFileConverter)

    def reject_export(_request):
        raise api.HTTPException(
            status_code=409,
            detail="The requested export state is not available.",
        )

    monkeypatch.setattr(api, "export_manual_geometry_dxf", reject_export)

    response = TestClient(api.app).post(
        "/api/export-dwg",
        json=geometry_payload(),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "The requested export state is not available."


def test_dwg_export_reports_unexpected_converter_errors_as_server_errors(
    monkeypatch,
    caplog,
) -> None:
    class BrokenODAFileConverter(FakeODAFileConverter):
        @staticmethod
        def convert(
            source_path,
            target_path,
            *,
            version: str,
            audit: bool,
            replace: bool,
        ) -> None:
            raise RuntimeError("internal converter diagnostic")

    monkeypatch.setattr(api, "odafc", BrokenODAFileConverter)

    with caplog.at_level("ERROR", logger="planline.api"):
        response = TestClient(api.app).post(
            "/api/export-dwg",
            json=geometry_payload(),
        )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "DWG conversion failed. Check the local server log; DXF export remains available."
    )
    assert "internal converter diagnostic" not in response.json()["detail"]
    assert "DWG conversion failed" in caplog.text
