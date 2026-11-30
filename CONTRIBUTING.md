# Contributing

## Development setup

```bash
python -m pip install -e "package[dev]"
```

## Checks

Run these before opening a pull request:

```bash
python scripts/validate_repository.py --build-dir "$BUILD_DIR" --evidence-file "$EVIDENCE_FILE"
```

Set `BUILD_DIR` to a temporary path that does not exist and `EVIDENCE_FILE` to
the file that should receive complete command output. The runner prints `OK` on
success or compact JSON identifying the failed stage and evidence file.

## Releases

Package metadata lives in `package/pyproject.toml`. The lifecycle helper owns
version changes during promotion. Record public release notes in `CHANGELOG.md`.

`.ceratops/sdlc/sdlc.yml` declares source checks, tests, Build, Install and Publish.
Build invokes `scripts/validate_repository.py` with `--build-receipt` and its
allocated artifact directory. It creates one wheel in that directory's `dist/`
subfolder, checks it with Twine, and writes the builder receipt only on success.
Ceratops owns the artifact directory and receipt. The runner owns and removes
its `.pdf-package-check-*` diagnostic scratch on exit, including failure.

Install passes the recorded wheel to `scripts/deploy_local_package.py`. That
helper runs through the Windows launcher `py -3.14`, checks wheel identity before
installation, and reads installed version and wheel origin afterward. That origin
must name the immutable accepted-wheel path. Matching installed state makes a
repeated call a no-op. It never rebuilds or creates source snapshots.

GitHub shipping merges the source changes. Publishing to PyPI is a separate,
explicit Publish action. Its release helper checks the version and remote tag,
then `--trigger-release` dispatches `.github/workflows/publish-pypi.yml` on the
version tag. That workflow uses PyPI trusted publishing and creates the matching
GitHub Release. Its filename remains bound to the existing PyPI publisher.

## Pull requests

- Keep changes scoped and explain the user-visible impact.
- Add or update tests when behavior changes.
- Keep reusable placement and recipe rendering in the package; keep template data and profile bindings in caller-owned declarative configuration.
