"""Run the repository's local and CI validation pipeline.

The caller may supply an evidence file and a new build directory. With
--package-only and no paths, the command owns an isolated temporary directory
and removes it on exit. SDLC supplies --build-receipt and its allocated artifact
directory to retain one checked wheel. Twine checks only this invocation's output.
Failures print a compact status and retain diagnostics at the caller’s path or
print them to stderr before owned scratch is removed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Never, TextIO

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
INTERNAL_ERROR = 2


class ArgumentError(Exception):
    """Raised when command-line arguments do not satisfy the runner contract."""


class CompactArgumentParser(argparse.ArgumentParser):
    """Raise parse errors so the entrypoint can preserve its JSON output contract."""

    def error(self, message: str) -> Never:
        raise ArgumentError(message)


def _emit_failure(stage: str, exit_code: int, evidence_path: Path | str) -> None:
    print(
        json.dumps(
            {
                "stage": stage,
                "exit_code": exit_code,
                "evidence_path": str(evidence_path),
            },
            separators=(",", ":"),
        )
    )


def _run_stage(stage: str, command: list[str], evidence: TextIO) -> int:
    """Keep the exact invocation, status and both streams in caller-owned evidence."""
    evidence.write(f"== {stage} ==\n")
    evidence.write(json.dumps({"command": command, "runtime": sys.executable}) + "\n")
    evidence.flush()
    try:
        result = subprocess.run(
            command, cwd=REPOSITORY_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
    except OSError as error:
        evidence.write(json.dumps({
            "exit_code": INTERNAL_ERROR, "stdout": "(empty)", "stderr": "(empty)",
            "error": f"{type(error).__name__}: {error}",
        }) + "\n")
        evidence.flush()
        return INTERNAL_ERROR
    evidence.write(json.dumps({
        "exit_code": result.returncode,
        "stdout": result.stdout or "(empty)", "stderr": result.stderr or "(empty)",
    }) + "\n")
    evidence.flush()
    return result.returncode


def run_validation(
    build_dir: Path, evidence_path: Path, *, package_only: bool = False,
    receipt_path: Path | None = None,
) -> int:
    """Run every validation stage and return its process exit code."""

    build_dir = build_dir.expanduser().resolve()
    evidence_path = evidence_path.expanduser().resolve()

    try:
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence = evidence_path.open("w", encoding="utf-8", newline="\n")
    except OSError:
        _emit_failure("evidence", INTERNAL_ERROR, evidence_path)
        return INTERNAL_ERROR

    with evidence:
        try:
            build_dir.mkdir(parents=True, exist_ok=False)
        except OSError as error:
            evidence.write(f"== prepare ==\n{type(error).__name__}: {error}\n")
            _emit_failure("prepare", INTERNAL_ERROR, evidence_path)
            return INTERNAL_ERROR

        commands = (
            *(() if package_only else (("ruff", [sys.executable, "-m", "ruff", "check", ".", "--config", "package/pyproject.toml"]),)),
            (
                "build",
                [
                    sys.executable,
                    "-m",
                    "build",
                    *(["--wheel"] if receipt_path is not None else []),
                    "--outdir",
                    str(build_dir),
                    "package",
                ],
            ),
        )

        for stage, command in commands:
            exit_code = _run_stage(stage, command, evidence)
            if exit_code:
                _emit_failure(stage, exit_code, evidence_path)
                return exit_code

        artifacts = sorted(path for path in build_dir.iterdir() if path.is_file())
        if not artifacts:
            evidence.write("No package artifacts were created.\n")
            _emit_failure("build", INTERNAL_ERROR, evidence_path)
            return INTERNAL_ERROR

        twine_command = [
            sys.executable,
            "-m",
            "twine",
            "check",
            *(str(path) for path in artifacts),
        ]
        exit_code = _run_stage("twine", twine_command, evidence)
        if exit_code:
            _emit_failure("twine", exit_code, evidence_path)
            return exit_code

    if receipt_path is not None:
        wheels = [path for path in artifacts if path.suffix == ".whl"]
        if len(wheels) != 1:
            _emit_failure("artifact", INTERNAL_ERROR, evidence_path)
            return INTERNAL_ERROR
        # The lifecycle owns this directory and receipt. Acceptance follows
        # successful wheel creation and Twine, never a partially written build.
        result = {
            "schema": "ceratops-builder-output", "status": "passed",
            "installationArtifactPath": wheels[0].relative_to(build_dir.parent).as_posix(),
            "artifacts": [{"type": "python-wheel",
                           "path": wheels[0].relative_to(build_dir.parent).as_posix()}],
        }
        try:
            receipt_path.write_text(json.dumps(result) + "\n", encoding="utf-8")
        except OSError:
            _emit_failure("receipt", INTERNAL_ERROR, evidence_path)
            return INTERNAL_ERROR
    print("OK")
    return 0


def _argument_value(arguments: Sequence[str], option: str) -> str:
    try:
        return arguments[arguments.index(option) + 1]
    except (ValueError, IndexError):
        return ""


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = CompactArgumentParser(add_help=False)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--evidence-file", type=Path)
    parser.add_argument("--package-only", action="store_true")
    parser.add_argument("--build-receipt", type=Path)
    try:
        options = parser.parse_args(arguments)
        if options.build_receipt is not None:
            if not options.package_only or options.build_dir is None or options.evidence_file is not None:
                parser.error("--build-receipt requires --package-only and --build-dir, without --evidence-file")
        elif bool(options.build_dir) != bool(options.evidence_file):
            parser.error("--build-dir and --evidence-file must be supplied together")
        if not options.package_only and options.build_dir is None:
            parser.error("--build-dir and --evidence-file are required for the combined check")
    except ArgumentError:
        _emit_failure(
            "arguments",
            INTERNAL_ERROR,
            _argument_value(arguments, "--evidence-file"),
        )
        return INTERNAL_ERROR
    if options.build_dir is not None and options.build_receipt is None:
        return run_validation(options.build_dir, options.evidence_file, package_only=options.package_only)
    # This invocation owns its scratch files. Keep failing subprocess output
    # available to the caller before the temporary directory is removed.
    with tempfile.TemporaryDirectory(prefix=".pdf-package-check-") as directory:
        scratch = Path(directory)
        evidence = scratch / "package.log"
        # Build keeps only its allocated output; standalone checks keep no output.
        output = options.build_dir / "dist" if options.build_receipt is not None else scratch / "dist"
        code = run_validation(output, evidence, package_only=True, receipt_path=options.build_receipt)
        if code and evidence.exists():
            print(evidence.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
