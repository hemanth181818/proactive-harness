# Install proactive-harness from this folder into %USERPROFILE%\.proactive-harness\venv (Windows).
# Uses uv when present (uv tool install), else the Python launcher (py) or python 3.9+. Installs nothing else.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (Get-Command uv -ErrorAction SilentlyContinue) { uv tool install --force $here; "Installed with uv. Run: proactive-harness init"; exit 0 }
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
if (-not $py) { "Python 3.9+ or uv is needed: https://docs.astral.sh/uv/"; exit 1 }
$venv = Join-Path $env:USERPROFILE ".proactive-harness\venv"
& $py.Source -m venv $venv
& (Join-Path $venv "Scripts\python.exe") -m pip install --quiet $here
"Installed. Run: $venv\Scripts\proactive-harness.exe init  (or add $venv\Scripts to PATH)"
