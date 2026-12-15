"""Checks for publishing the bundle to the versioned cdn.holoviz.org path."""

import importlib.util
import io
import re
from http.client import HTTPMessage
from pathlib import Path

import pytest
from panel.io.resources import component_resource_path, extension_cdn_map, resolve_resource_cdn
from panel.util import base_version

from panel_reactflow import ReactFlow
from panel_reactflow.base import CDN_BASE, DIST_PATH, __version__

ROOT = Path(__file__).parents[1]

_spec = importlib.util.spec_from_file_location("_test_cdn", ROOT / "scripts" / "cdn.py")
cdn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cdn)


def _cdn_url(path):
    """The CDN URL Panel substitutes for a component resource under the extension dist."""
    url = component_resource_path(ReactFlow, "_bundle", path)
    for prefix, cdn_url in extension_cdn_map():
        if url.startswith(prefix):
            return cdn_url + url.removeprefix(prefix)
    raise AssertionError(f"{url} is not served from an extension with a CDN")


def _panel_urls():
    esm = ReactFlow._esm.read_text(encoding="utf-8")
    relative = re.findall(r'"/((?:icons|css)/[^"?#]+)"', esm)
    paths = [ReactFlow._bundle, *ReactFlow._stylesheets, *(DIST_PATH / name for name in relative)]
    return {path: _cdn_url(path) for path in paths}


def _wheel(tmp_path, version, files=cdn.REQUIRED):
    info = tmp_path / f"panel_reactflow-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Name: panel-reactflow\nVersion: {version}\n")
    dist = tmp_path / "panel_reactflow" / "dist"
    for name in files:
        (dist / name).parent.mkdir(parents=True, exist_ok=True)
        (dist / name).write_text(name)
    return tmp_path


def test_uploaded_files_cover_every_url_panel_generates(tmp_path):
    urls = _panel_urls()
    esm = ReactFlow._render_esm(compiled=True, server=True).removeprefix("./").split("?")[0]
    assert _cdn_url(DIST_PATH / esm.removeprefix("static/extensions/panel-reactflow/")) in urls.values()
    for path, url in urls.items():
        assert url.startswith(f"{CDN_BASE}/")
        assert resolve_resource_cdn(path) == url

    requested = {url.removeprefix(f"{CDN_BASE}/") for url in urls.values()}
    assert "icons/gear.svg" in requested
    assert requested <= cdn.REQUIRED
    assert requested <= cdn.assets(_wheel(tmp_path, "1.2.3") / "panel_reactflow" / "dist")


def test_check_publishes_under_cdn_base():
    assert CDN_BASE == f"{cdn.CDN_ROOT}/v{base_version(__version__)}"


def test_workflow_uploads_every_asset_type_to_the_checked_path():
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text()
    assert "cdn.py types | while read -r ext mime" in workflow
    assert '"s3://cdn.holoviz.org/panel-reactflow/${CDN_PATH}/"' in workflow
    assert "path: wheel/panel_reactflow/dist/" in workflow


@pytest.mark.parametrize(
    ("version", "path", "prerelease"),
    [("1.2.3", "v1.2.3", "false"), ("1.2.3rc4", "v1.2.3", "true"), ("1.2.3a1", "v1.2.3", "true")],
)
def test_release_tag_matches_wheel(tmp_path, version, path, prerelease):
    result = cdn.check(_wheel(tmp_path, version), f"v{version}")
    assert result["path"] == path
    assert result["prerelease"] == prerelease
    assert ("immutable" in result["cache"]) == (prerelease == "false")


@pytest.mark.parametrize(
    ("version", "tag"),
    [
        ("1.2.3rc4", "v1.2.3"),
        ("1.2.3rc4", "v1.2.3rc5"),
        ("1.2.3", "1.2.3"),
        ("0.0.0", "v0.0.0"),
        ("1.2.3.dev5", "v1.2.3.dev5"),
        ("1.2.3.post1", "v1.2.3.post1"),
        ("1.2.3+local", "v1.2.3+local"),
    ],
)
def test_reject_unpublishable_tags(tmp_path, version, tag):
    with pytest.raises(ValueError, match="release tag"):
        cdn.check(_wheel(tmp_path, version), tag)


def test_reject_missing_assets(tmp_path):
    wheel = _wheel(tmp_path, "1.2.3", cdn.REQUIRED - {"icons/gear.svg"})
    with pytest.raises(ValueError, match="missing.*icons/gear.svg"):
        cdn.check(wheel, "v1.2.3")


def test_reject_assets_the_upload_would_skip(tmp_path):
    wheel = _wheel(tmp_path, "1.2.3", {*cdn.REQUIRED, "fonts/icons.woff2"})
    with pytest.raises(ValueError, match="skips.*fonts/icons.woff2"):
        cdn.check(wheel, "v1.2.3")


@pytest.mark.parametrize("bad_header", [None, "Content-Type", "Access-Control-Allow-Origin", "Cache-Control"])
def test_smoke_checks_packaged_files_and_headers(tmp_path, monkeypatch, bad_header):
    dist = _wheel(tmp_path, "1.2.3") / "panel_reactflow" / "dist"
    root = f"{cdn.CDN_ROOT}/v1.2.3/"
    fetched = []

    def fetch(request, timeout):
        assert request.full_url.startswith(root)
        assert request.get_header("Origin")
        path = dist / request.full_url.removeprefix(root)
        fetched.append(path.relative_to(dist).as_posix())
        response = io.BytesIO(path.read_bytes())
        response.status = 200
        response.headers = HTTPMessage()
        response.headers["Content-Type"] = cdn.TYPES[path.suffix]
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Cache-Control"] = cdn.FINAL_CACHE
        if bad_header:
            del response.headers[bad_header]
        return response

    monkeypatch.setattr(cdn, "urlopen", fetch)
    if bad_header:
        with pytest.raises(ValueError, match=bad_header):
            cdn.smoke(dist, "v1.2.3", cdn.FINAL_CACHE)
    else:
        cdn.smoke(dist, "v1.2.3", cdn.FINAL_CACHE)
        assert set(fetched) == cdn.REQUIRED
