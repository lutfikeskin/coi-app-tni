# Run from the repository root after reviewing changes to requirements*.txt.
$ErrorActionPreference = 'Stop'
uv pip compile requirements-dev.txt --python-version 3.12 --universal --output-file requirements.lock --no-header
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output 'Review requirements.lock and run the locked Python 3.12 tests before merging.'
