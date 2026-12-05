import pytest
from fastapi.testclient import TestClient

from planline.api import app
from planline.documentation import discover_documents, safe_document_path


def test_application_root_and_dashboard_route_open_dashboard() -> None:
    client = TestClient(app)
    for path in ("/", "/dashboard"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Planline — Projects" in response.text
        assert 'href="/drawing"' in response.text
        assert 'href="/ocr"' in response.text
        assert 'href="/settings"' in response.text


def test_drawing_has_its_own_route() -> None:
    response = TestClient(app).get("/drawing")
    assert response.status_code == 200
    assert "Drawing workspace" in response.text
    assert 'href="/" aria-label="Planline dashboard"' in response.text


def test_all_workspaces_use_shared_theme_control_and_navigation() -> None:
    client = TestClient(app)
    for path in ("/", "/dashboard", "/drawing", "/ocr", "/settings", "/architecture", "/documentation"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'id="themeToggle"' in response.text
        assert 'href="/documentation"' in response.text
        assert 'src="/theme.js" defer' in response.text
        assert 'href="/" aria-label="Planline dashboard"' in response.text
        assert 'href="/planline-ui.css"' in response.text
        assert 'href="/styles.css"' not in response.text
        assert 'href="/product-shell.css"' not in response.text
        assert 'href="/planline-studio.css"' not in response.text
        assert "dashboard.css" not in response.text
        assert "settings.css" not in response.text
        assert "ocr-studio.css" not in response.text


def test_architecture_route_redirects_into_documentation_library() -> None:
    client = TestClient(app)
    legacy = client.get("/architecture", follow_redirects=False)
    assert legacy.status_code == 308
    assert legacy.headers["location"] == "/documentation/ARCHITECTURE.md"

    response = client.get("/architecture")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<article class="documentation-article">' in response.text
    assert "Application structure" in response.text


def test_local_documentation_hub_and_markdown_routes_work() -> None:
    client = TestClient(app)
    index = client.get("/documentation")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert "Documentation" in index.text
    assert "ENGINEERING_ROADMAP.md" in index.text
    assert client.get("/documentation/PLANLINE_ARCHITECTURE.md").status_code == 404
    assert 'href="/documentation/ARCHITECTURE.md"' in index.text

    article = client.get("/documentation/ENGINEERING_ROADMAP.md")
    assert article.status_code == 200
    assert article.headers["content-type"].startswith("text/html")
    assert '<article class="documentation-article">' in article.text


def test_local_documentation_serves_images_and_rejects_traversal() -> None:
    client = TestClient(app)
    image = client.get("/docs/rysunek.png")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/png")
    assert image.content.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10)))

    assert client.get("/documentation/%252e%252e/README.md").status_code in {404, 422}
    assert client.get("/docs/%252e%252e/README.md").status_code in {404, 422}


def test_architecture_and_documentation_have_mobile_navigation_controls() -> None:
    client = TestClient(app)
    architecture = client.get("/architecture")
    documentation = client.get("/documentation")
    for response in (architecture, documentation):
        assert response.status_code == 200
        assert 'class="nav-menu-toggle"' in response.text
        assert 'id="primaryNavigation"' in response.text
        assert 'href="#mainContent"' in response.text
        assert 'href="/documentation"' in response.text
    assert 'href="/documentation/ARCHITECTURE.md"' in documentation.text
    assert 'href="/architecture"' not in architecture.text
    assert "--docs-anchor-offset" in architecture.text
    assert "ResizeObserver" in architecture.text


def test_document_catalog_does_not_follow_symlinks_outside_docs(tmp_path) -> None:
    docs_root = tmp_path / "docs"
    docs_root.mkdir()
    private_file = tmp_path / "private.md"
    private_file.write_text("# Private title", encoding="utf-8")
    try:
        (docs_root / "external.md").symlink_to(private_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are not available in this environment")

    assert discover_documents(docs_root) == []


def test_documentation_source_assets_download_instead_of_rendering() -> None:
    client = TestClient(app)
    source = client.get("/docs/archive/planline-webui-prototype/backend/app.py")
    assert source.status_code == 200
    assert source.headers["content-disposition"].startswith("attachment;")
    assert source.headers["content-type"].startswith("text/x-python") or source.headers["content-type"].startswith("text/plain")

    hidden = client.get("/docs/.hidden-secret.txt")
    assert hidden.status_code == 404


def test_workspace_footers_link_to_the_documentation_hub() -> None:
    client = TestClient(app)
    for path in ("/drawing", "/ocr", "/settings"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.text.count('href="/documentation">Documentation</a>') >= 2


def test_documentation_routes_treat_nul_paths_as_not_found(tmp_path) -> None:
    docs_root = tmp_path / "docs"
    docs_root.mkdir()
    with pytest.raises(FileNotFoundError):
        safe_document_path(docs_root, "invalid\\x00name.md")

    response = TestClient(app).get("/docs/%00")
    assert response.status_code == 404


def test_live_desktop_routes_serve_shared_workspaces_without_static_preview_shim() -> None:
    client = TestClient(app)
    expected = {
        "/": "dashboard.js",
        "/drawing": "app.js",
        "/ocr": "ocr-studio.js",
        "/settings": "settings.js",
    }
    for route, script in expected.items():
        response = client.get(route)
        assert response.status_code == 200
        assert f'src="/{script}" defer></script>' in response.text
        assert 'src="/preview.js"' not in response.text
        assert "STATIC DESKTOP PREVIEW" not in response.text
        assert 'href="/planline-ui.css"' in response.text
        assert 'href="/styles.css"' not in response.text
        assert 'href="/product-shell.css"' not in response.text
        assert 'href="/planline-studio.css"' not in response.text
