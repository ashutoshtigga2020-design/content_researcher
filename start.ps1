param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = "Stop"
$RootDir = $PSScriptRoot
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RootDir ".env"
$EnvExample = Join-Path $RootDir ".env.example"

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  ClipVault Local — Full Stack Launcher" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

# 1. Ensure .env exists
if (-not (Test-Path $EnvFile)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "[+] Created .env from .env.example (edit .env to add API keys or change VLM_PROVIDER)." -ForegroundColor Yellow
}

# 2. Ensure backend virtual environment exists
if (-not (Test-Path $PythonExe)) {
    Write-Host "[!] backend\.venv not found. Creating virtual environment and installing dependencies..." -ForegroundColor Yellow
    Push-Location $BackendDir
    python -m venv .venv
    & $PythonExe -m pip install -e ".[dev]"
    Pop-Location
}

# 3. Ensure frontend node_modules exists
if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Host "[!] frontend\node_modules not found. Running npm install..." -ForegroundColor Yellow
    Push-Location $FrontendDir
    npm install
    Pop-Location
}

# 4. Verify MongoDB is reachable on localhost:27017
function Test-TcpPort([string]$HostName, [int]$Port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $async.AsyncWaitHandle.WaitOne(1000, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($async)
            $client.Close()
            return $true
        }
        $client.Close()
        return $false
    } catch {
        return $false
    }
}

if (-not (Test-TcpPort "127.0.0.1" 27017)) {
    Write-Host "[!] MongoDB is not listening on 127.0.0.1:27017. Attempting to start MongoDB..." -ForegroundColor Yellow
    $mongoSvc = Get-Service -Name "MongoDB" -ErrorAction SilentlyContinue
    if ($mongoSvc) {
        Start-Service -Name "MongoDB" -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    } elseif (Get-Command docker -ErrorAction SilentlyContinue) {
        Push-Location $RootDir
        docker compose up -d mongodb
        Pop-Location
        Start-Sleep -Seconds 3
    }
    if (-not (Test-TcpPort "127.0.0.1" 27017)) {
        Write-Host "[X] MongoDB is still not reachable on 127.0.0.1:27017. Start MongoDB or set MONGODB_URI in .env." -ForegroundColor Red
        exit 1
    }
}
Write-Host "[OK] MongoDB is reachable on 127.0.0.1:27017" -ForegroundColor Green

# 5. Pick an available backend port (auto-fallback if 8000 is already occupied)
if (Test-TcpPort "127.0.0.1" $BackendPort) {
    Write-Host "[!] Port $BackendPort is already in use; switching ClipVault backend to port 8011." -ForegroundColor Yellow
    $BackendPort = 8011
}

$ApiUrl = "http://127.0.0.1:$BackendPort"
$FrontendUrl = "http://127.0.0.1:$FrontendPort"
$env:VITE_API_TARGET = $ApiUrl

Write-Host "[+] Starting FastAPI backend on $ApiUrl ..." -ForegroundColor Cyan
$backendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort", "--reload" `
    -WorkingDirectory $BackendDir `
    -PassThru -NoNewWindow

Write-Host "[+] Starting React Vite frontend on $FrontendUrl ..." -ForegroundColor Cyan
$frontendProc = Start-Process -FilePath "cmd.exe" `
    -ArgumentList "/c", "npm run dev -- --host 127.0.0.1 --port $FrontendPort" `
    -WorkingDirectory $FrontendDir `
    -PassThru -NoNewWindow

try {
    # Wait for backend health check
    $healthy = $false
    for ($i = 0; $i -lt 30; $i++) {
        try {
            $h = Invoke-RestMethod -Uri "$ApiUrl/api/v1/health" -TimeoutSec 2
            if ($h.status -eq "ok") {
                $healthy = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 500
        }
    }

    Write-Host ""
    if ($healthy) {
        Write-Host "[OK] ClipVault Local is running!" -ForegroundColor Green
    } else {
        Write-Host "[!] Backend is still starting up..." -ForegroundColor Yellow
    }
    Write-Host "    Review Studio UI : $FrontendUrl" -ForegroundColor White
    Write-Host "    API Swagger Docs : $ApiUrl/docs" -ForegroundColor White
    Write-Host "    Health Endpoint  : $ApiUrl/api/v1/health" -ForegroundColor White
    Write-Host ""
    Write-Host "Press Ctrl+C to stop both servers cleanly." -ForegroundColor DarkGray

    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Seconds 1
    }
} finally {
    Write-Host "`n[!] Shutting down ClipVault Local servers..." -ForegroundColor Yellow
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($frontendProc -and -not $frontendProc.HasExited) {
        taskkill /PID $frontendProc.Id /T /F 2>$null | Out-Null
    }
    Write-Host "[OK] Stopped cleanly." -ForegroundColor Green
}
