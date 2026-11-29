#!/usr/bin/env python3
"""Verify current application component versions without rewriting historical release manifests."""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _runtime_version(root: Path) -> str:
    text = (root / "services/api/app/version.py").read_text(encoding="utf-8")
    match = re.search(r'(?m)^SOFTWARE_VERSION\s*=\s*"([^"]+)"', text)
    if not match:
        raise ValueError("SOFTWARE_VERSION is missing from services/api/app/version.py")
    return match.group(1)


def collect_versions(root: Path = ROOT) -> dict[str, str]:
    web = json.loads((root / "apps/web/package.json").read_text(encoding="utf-8"))
    web_lock = json.loads((root / "apps/web/package-lock.json").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((root / "services/api/pyproject.toml").read_text(encoding="utf-8"))
    uv_lock = tomllib.loads((root / "services/api/uv.lock").read_text(encoding="utf-8"))
    project = pyproject["project"]
    roots = [row for row in uv_lock.get("package", []) if row.get("name") == project["name"]]
    if len(roots) != 1:
        raise ValueError("uv.lock must contain exactly one backend project package")
    readme = (root / "README.md").read_text(encoding="utf-8")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    readme_match = re.search(r"(?m)^# PitGuard V([0-9]+\.[0-9]+\.[0-9]+)", readme)
    changelog_match = re.search(r"(?m)^## V([0-9]+\.[0-9]+\.[0-9]+)", changelog)
    if not readme_match or not changelog_match:
        raise ValueError("README or CHANGELOG does not declare a current release version")
    historical_manifest = json.loads(
        (root / "RELEASE_SOURCE_MANIFEST.json").read_text(encoding="utf-8")
    )
    return {
        "runtime": _runtime_version(root),
        "frontend_package": str(web.get("version", "")),
        "frontend_lock": str(web_lock.get("version", "")),
        "frontend_lock_root": str(web_lock.get("packages", {}).get("", {}).get("version", "")),
        "backend_pyproject": str(project.get("version", "")),
        "backend_uv_lock": str(roots[0].get("version", "")),
        "readme": readme_match.group(1),
        "changelog": changelog_match.group(1),
        "historical_release_manifest": str(historical_manifest.get("version", "")),
    }


def validate_versions(versions: dict[str, str]) -> str:
    required = (
        "runtime", "frontend_package", "frontend_lock", "frontend_lock_root",
        "backend_pyproject", "backend_uv_lock", "readme", "changelog",
    )
    missing = [key for key in required if not versions.get(key)]
    if missing:
        raise ValueError("Missing current version fields: " + ", ".join(missing))
    expected = versions["runtime"]
    mismatches = {key: value for key, value in versions.items()
                  if key in required and value != expected}
    if mismatches:
        details = ", ".join(f"{key}={value}" for key, value in mismatches.items())
        raise ValueError(f"Current component version mismatch; expected {expected}; {details}")
    return expected


def main() -> int:
    try:
        versions = collect_versions()
        current = validate_versions(versions)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print("[PitGuard] CURRENT VERSION CONTRACT FAILED:", exc, file=sys.stderr)
        return 1
    print(f"[PitGuard] Current component versions: {current}")
    print("[PitGuard] Historical release manifest retained:", versions["historical_release_manifest"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
