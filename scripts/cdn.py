"""Check the unpacked release wheel before upload and verify its assets on the CDN."""

import argparse
import os
import re
from importlib.metadata import distributions
from pathlib import Path
from urllib.request import Request, urlopen

CDN_ROOT = "https://cdn.holoviz.org/panel-reactflow"

TYPES = {
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}

REQUIRED = {
    "panel-reactflow.bundle.js",
    "panel-reactflow.bundle.css",
    "css/reactflow.css",
    "icons/gear.svg",
}

FINAL_CACHE = "public, max-age=31536000, immutable"
PRERELEASE_CACHE = "public, max-age=300"


def assets(dist: Path) -> set[str]:
    """The files under ``dist`` that the workflow uploads."""
    return {path.relative_to(dist).as_posix() for path in dist.rglob("*") if path.is_file() and path.suffix in TYPES}


def check(wheel: Path, tag: str) -> dict[str, str]:
    """Validate the tag against the wheel and return where and how its assets are published.

    ``panel_reactflow.base.CDN_BASE`` points at ``v{base_version}``, so a
    pre-release shares the path of its final release.
    """
    (package,) = distributions(path=[str(wheel)])
    version = package.version
    release = re.fullmatch(r"v(\d+\.\d+\.\d+)((?:a|b|rc)\d+)?", tag)
    if not release or tag == "v0.0.0" or tag != f"v{version}":
        raise ValueError(f"Expected a release tag matching wheel version {version}, got {tag}")
    dist = wheel / "panel_reactflow" / "dist"
    files = {path.relative_to(dist).as_posix() for path in dist.rglob("*") if path.is_file()}
    if unknown := files - assets(dist):
        raise ValueError(f"Wheel dist has files the CDN upload skips: {sorted(unknown)}")
    if missing := REQUIRED - files:
        raise ValueError(f"Wheel dist is missing files Panel requests from the CDN: {sorted(missing)}")
    prerelease = bool(release.group(2))
    return {
        "path": f"v{release.group(1)}",
        "prerelease": str(prerelease).lower(),
        "cache": PRERELEASE_CACHE if prerelease else FINAL_CACHE,
    }


def smoke(dist: Path, path: str, cache: str) -> None:
    """Fetch every uploaded file, checking the response a cross-origin app would get."""
    origin = "https://example.org"
    for name in sorted(assets(dist)):
        url = f"{CDN_ROOT}/{path}/{name}"
        with urlopen(Request(url, headers={"Origin": origin}), timeout=30) as response:
            headers = response.headers
            if response.status != 200 or response.read() != (dist / name).read_bytes():
                raise ValueError(f"{url}: expected HTTP 200 and the packaged file")
            if headers.get_content_type() != TYPES[Path(name).suffix]:
                raise ValueError(f"{url}: unexpected Content-Type: {headers['Content-Type']}")
            if headers.get("Access-Control-Allow-Origin") not in ("*", origin):
                raise ValueError(f"{url}: missing or invalid Access-Control-Allow-Origin")
            if headers.get("Cache-Control") != cache:
                raise ValueError(f"{url}: expected Cache-Control {cache!r}, got {headers.get('Cache-Control')!r}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "types", "smoke"])
    parser.add_argument("directory", type=Path, nargs="?")
    args = parser.parse_args()
    if args.command == "check":
        for key, value in check(args.directory, os.environ["CDN_TAG"]).items():
            print(f"{key}={value}")  # noqa: T201
    elif args.command == "types":
        for suffix, mime in TYPES.items():
            print(suffix.lstrip("."), mime)  # noqa: T201
    else:
        smoke(args.directory, os.environ["CDN_PATH"], os.environ["CDN_CACHE"])
