# pdf-form-tools

Python helpers for filling scanned PDF forms, placing text and images, and
rendering declarative form recipes. The public import remains `pdf_form_tools`;
Python 3.11 through 3.14 are supported.

Install the published package with `python -m pip install pdf-form-tools`.
The [package guide](package/README.md) contains the API examples.

## Repository layout

- `package/` owns the distributable project, its metadata and `src/pdf_form_tools`.
- `scripts/` owns repository tools and their separate Python project.
- `tests/` owns package and repository-operation tests.
- `.ceratops/sdlc/sdlc.yml` declares repository checks and delivery actions.

## Development

Run commands from the repository root:

```bash
python -m pip install -e "package[dev]"
python -m ruff check . --config package/pyproject.toml
python scripts/validate_repository.py --package-only --build-dir "$BUILD_DIR" --evidence-file "$EVIDENCE_FILE"
```

The package-check runner requires a new build directory and removes its own
scratch when no explicit paths are supplied. Pass a caller-owned temp base to
`scripts/run-tests.py --temporary-root <path>`; each checkout keeps test files
in its own `.pytest-scratch` directory until its workers finish. After a forced
stop, let the workers exit before running tests again. Shared check outcomes
remain owned by `scripts/write_check_results.py`.

See [CONTRIBUTING.md](CONTRIBUTING.md) for contributor and release guidance.
