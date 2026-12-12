param(
    [switch]$VerifyOnly,
    [switch]$StopOnly,
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $env:LOCALAPPDATA "stealth-meeting-ai-venv"
$RuntimeDir = Join-Path $env:LOCALAPPDATA "stealth-meeting-ai-runtime"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonW = Join-Path $VenvDir "Scripts\pythonw.exe"
$ReqFile = Join-Path $ProjectRoot "requirements.txt"
$EnvFile = Join-Path $ProjectRoot ".env"
$EnvExample = Join-Path $ProjectRoot ".env.example"

# Always stop any existing instance cleanly first
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*stealth-meeting-ai*run.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 300

if ($StopOnly) {
    Write-Host "[Stopped] Background assistant closed cleanly." -ForegroundColor Yellow
    exit 0
}

if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "[Setup] Creating Windows virtual environment..." -ForegroundColor Cyan
    python -m venv $VenvDir
}

$MarkerFile = Join-Path $VenvDir ".deps_installed_v2"
if (-not (Test-Path $MarkerFile)) {
    Write-Host "[Setup] Installing dependencies..." -ForegroundColor Cyan
    & $VenvPython -m pip install --disable-pip-version-check -r $ReqFile
    New-Item -ItemType File -Path $MarkerFile -Force | Out-Null
}

if ($VerifyOnly) {
    $VerifyScript = Join-Path $ProjectRoot "verify_setup.py"
    & $VenvPython $VerifyScript
    exit $LASTEXITCODE
}

# Sync tiny ~45KB source + .env to native Windows C:\ runtime directory so
# VS Code, WSL terminal, and even WSL itself can be completely closed!
New-Item -ItemType Directory -Path (Join-Path $RuntimeDir "src") -Force | Out-Null
Copy-Item (Join-Path $ProjectRoot "run.py") (Join-Path $RuntimeDir "run.py") -Force
Copy-Item (Join-Path $ProjectRoot ".env") (Join-Path $RuntimeDir ".env") -Force
Copy-Item (Join-Path $ProjectRoot ".env.example") (Join-Path $RuntimeDir ".env.example") -Force
Copy-Item (Join-Path $ProjectRoot "src\*.py") (Join-Path $RuntimeDir "src\") -Force

$RuntimeScript = Join-Path $RuntimeDir "run.py"

if ($Foreground) {
    & $VenvPython $RuntimeScript
    exit $LASTEXITCODE
}

# Launch completely detached windowless GUI process (survives closing terminal & VS Code!)
$CmdLine = "`"$VenvPythonW`" `"$RuntimeScript`""
$Result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $CmdLine
    CurrentDirectory = $RuntimeDir
}
if ($Result.ReturnValue -eq 0) {
    Write-Host "[Active in Background] PID: $($Result.ProcessId)" -ForegroundColor Green
    Write-Host "100% Detached! You can now CLOSE this terminal and CLOSE VS Code completely!" -ForegroundColor Cyan
} else {
    Write-Error "Failed to launch detached process (Code $($Result.ReturnValue))"
}
