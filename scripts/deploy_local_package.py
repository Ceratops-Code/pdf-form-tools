"""Install the lifecycle's accepted wheel into the running PC Python.

SDLC supplies --accepted-artifacts. Wheel metadata is checked before changing
the interpreter. Installed version and the PEP 610 wheel digest prove current
state, so fresh calls after interruption repeat only an unmet installation.
No snapshot or recovery record is created. The target does not need pip.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from email.parser import BytesParser

REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parents[1]
INTERNAL_ERROR = 2


@dataclass(frozen=True)
class DeployFailure(Exception):
    """Carry one compact deployment-stage failure to the CLI boundary."""

    stage: str
    exit_code: int
    detail: str


def stage_failure_evidence(command: list[str], result: subprocess.CompletedProcess[str]) -> str:
    """Return both streams and exact argv, with URL credentials removed."""
    detail = json.dumps({
        "command": command, "runtime": sys.executable, "exit_code": result.returncode,
        "stdout": result.stdout or "(empty)", "stderr": result.stderr or "(empty)",
    })
    return re.sub(r"(https?://)[^/@\s]+@", r"\1<redacted>@", detail)


def _run_stage(
    stage: str,
    command: list[str],
    *,
    cwd: pathlib.Path,
) -> subprocess.CompletedProcess[str]:
    """Run one argv-only deployment stage."""

    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as error:
        raise DeployFailure(
            stage,
            INTERNAL_ERROR,
            json.dumps({"command": command, "runtime": sys.executable, "exit_code": None,
                        "stdout": "(empty)", "stderr": "(empty)",
                        "error": f"{type(error).__name__}: {error}"}),
        ) from error
    if result.returncode:
        raise DeployFailure(stage, result.returncode, stage_failure_evidence(command, result))
    return result


def _resolved_repository() -> pathlib.Path:
    """Resolve the configured repository root or fail compactly."""

    try:
        resolved = REPOSITORY_ROOT.expanduser().resolve(strict=True)
    except OSError as error:
        raise DeployFailure(
            "source", INTERNAL_ERROR, f"repository is unavailable: {error}"
        ) from error
    if not resolved.is_dir():
        raise DeployFailure(
            "source", INTERNAL_ERROR, "repository root is not a directory"
        )
    return resolved


def _project_identity(repository_root: pathlib.Path) -> tuple[str, str]:
    """Read the static distribution name and version from ``package/pyproject.toml``."""

    try:
        with (repository_root / "package" / "pyproject.toml").open("rb") as stream:
            value = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise DeployFailure(
            "metadata", INTERNAL_ERROR, f"could not read package/pyproject.toml: {error}"
        ) from error
    project = value.get("project")
    if not isinstance(project, Mapping):
        raise DeployFailure(
            "metadata", INTERNAL_ERROR, "package/pyproject.toml has no project table"
        )
    name = project.get("name")
    version = project.get("version")
    if not isinstance(name, str) or not name or not isinstance(version, str) or not version:
        raise DeployFailure(
            "metadata", INTERNAL_ERROR, "project name and version must be static text"
        )
    return name, version


def deploy_local_package(accepted_artifacts: Mapping[str, object]) -> None:
    """Install only the selected wheel; fresh calls converge from package metadata."""
    repository_root = _resolved_repository()
    name, expected_version = _project_identity(repository_root)
    supplied = accepted_artifacts.get("deliverables.packages.pdf-form-tools")
    if not isinstance(supplied, list) or len(supplied) != 1 or not isinstance(supplied[0], str):
        raise DeployFailure("artifact", INTERNAL_ERROR, "expected one accepted wheel")
    wheel = pathlib.Path(supplied[0])
    if not wheel.is_absolute():
        wheel = repository_root / wheel
    try:
        wheel = wheel.resolve(strict=True)
        with zipfile.ZipFile(wheel) as archive:
            metadata_files = [item for item in archive.namelist() if item.endswith(".dist-info/METADATA")]
            if len(metadata_files) != 1:
                raise ValueError("wheel must have one distribution metadata record")
            metadata = BytesParser().parsebytes(archive.read(metadata_files[0]))
        if str(metadata["Name"]).replace("_", "-").casefold() != name.replace("_", "-").casefold():
            raise ValueError("wheel distribution differs from the package project")
        if metadata["Version"] != expected_version:
            raise ValueError("wheel version differs from the package project")
        with wheel.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise DeployFailure("artifact", INTERNAL_ERROR, f"{type(error).__name__}: {error}") from error
    try:
        installed = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        installed = None
    if installed is not None and installed.version == expected_version:
        try:
            direct_url = json.loads(installed.read_text("direct_url.json") or "{}")
        except (ValueError, TypeError):
            direct_url = {}
        if direct_url.get("archive_info", {}).get("hashes", {}).get("sha256") == digest:
            return
    uv = shutil.which("uv")
    if uv is None:
        raise DeployFailure("prerequisite", INTERNAL_ERROR, "uv is unavailable")
    _run_stage("install", [
        uv, "pip", "install", "--python", sys.executable, "--reinstall", "--no-deps", str(wheel),
    ], cwd=repository_root)
    try:
        installed = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError as error:
        raise DeployFailure("installed-state", INTERNAL_ERROR, f"installed distribution not found: {name}") from error
    if installed.version != expected_version:
        raise DeployFailure("installed-state", INTERNAL_ERROR,
                            f"expected {expected_version}, found {installed.version}")
    try:
        direct_url = json.loads(installed.read_text("direct_url.json") or "{}")
    except (ValueError, TypeError) as error:
        raise DeployFailure("installed-state", INTERNAL_ERROR, f"unreadable wheel origin: {error}") from error
    if direct_url.get("archive_info", {}).get("hashes", {}).get("sha256") != digest:
        raise DeployFailure("installed-state", INTERNAL_ERROR, "installed wheel digest differs from the accepted wheel")


def _emit_failure(error: DeployFailure) -> None:
    print(
        json.dumps(
            {
                "stage": error.stage,
                "exit_code": error.exit_code,
                "detail": error.detail,
            },
            separators=(",", ":"),
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Deploy locally and emit only ``OK`` or one compact failure object."""

    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if len(arguments) != 2 or arguments[0] != "--accepted-artifacts":
            raise DeployFailure("arguments", INTERNAL_ERROR, "--accepted-artifacts JSON is required")
        try:
            artifacts = json.loads(arguments[1])
        except ValueError as error:
            raise DeployFailure("arguments", INTERNAL_ERROR, f"invalid artifact mapping: {error}") from error
        if not isinstance(artifacts, Mapping):
            raise DeployFailure("arguments", INTERNAL_ERROR, "artifact mapping must be an object")
        deploy_local_package(artifacts)
    except DeployFailure as error:
        _emit_failure(error)
        return error.exit_code if error.exit_code > 0 else 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
