# ops/check-quality.ps1
# Подготовка локальных инструментов, тесты и проверка обоих профилей Compose.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
foreach ($name in @("temp","pycache","coverage","ruff_cache","logs","browser","reports","pytest_cache")) {
    New-Item -ItemType Directory -Force -Path ".tmp/$name" | Out-Null
}
$env:TEMP = $env:TMP = $env:TMPDIR = "$PWD\.tmp\temp"
$env:PYTHONPYCACHEPREFIX = "$PWD\.tmp\pycache"
$env:RUFF_CACHE_DIR = "$PWD\.tmp\ruff_cache"
$env:COVERAGE_FILE = "$PWD\.tmp\coverage\.coverage"
$env:UV_CACHE_DIR = "$PWD\.tmp\uv_cache"
$env:UV_PROJECT_ENVIRONMENT = "$PWD\.tmp\venv"
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\.tmp\browser"
$env:PYTHONUTF8 = "1"
# Проверяет код завершения даже в Windows PowerShell 5.
function Invoke-LetterCheck {
    param([string] $Executable, [string[]] $Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable ($LASTEXITCODE)" }
}
Invoke-LetterCheck uv @("sync","--frozen","--group","browser")
$python = "$PWD\.tmp\venv\Scripts\python.exe"
$ruff = "$PWD\.tmp\venv\Scripts\ruff.exe"
Invoke-LetterCheck $ruff @("check","app","scripts","tests")
Invoke-LetterCheck $ruff @("format","--check","app","scripts","tests")
Invoke-LetterCheck $python @("-m","pytest","-q","--tb=short","--basetemp=.tmp/temp/pytest-win-$PID","--cov=app","--cov-branch")
Invoke-LetterCheck node @("--test","tests/ui.test.mjs")
Get-ChildItem app/static/js -Filter *.js | ForEach-Object { Invoke-LetterCheck node @("--check",$_.FullName) }
Invoke-LetterCheck git @("diff","--check")
Invoke-LetterCheck git @("diff","--cached","--check")
if (Get-Command docker -ErrorAction SilentlyContinue) {
    Invoke-LetterCheck $python @("scripts/compose_check.py")
}
