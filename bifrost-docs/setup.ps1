<#
.SYNOPSIS
    bifrost-docs first-run setup
.DESCRIPTION
    Creates directories, verifies Ollama (native), starts compose stack, pulls models.
.EXAMPLE
    .\setup.ps1 -Profile dev
#>

param(
    [ValidateSet("dev", "prod")]
    [string]$Profile = "dev"
)

Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  bifrost-docs setup (profile: $Profile)" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# ── Step 0: Create directory structure ──────────────────────
Write-Host ""
Write-Host "[0/5] Creating directory structure..." -ForegroundColor Yellow

$allDirs = @(
    'D:\Docker\bifrost-docs\data\postgres'
    'D:\Docker\bifrost-docs\data\redis'
    'D:\Docker\bifrost-docs\data\paperless'
    'D:\Docker\bifrost-docs\data\n8n'
    'D:\Docker\bifrost-docs\data\ntfy'
    'D:\Docker\bifrost-docs\export'
    'D:\Docker\bifrost-docs\media'
    'D:\Docker\bifrost-cache\qdrant'
    'D:\Docker\bifrost-cache\open-webui'
    'D:\Docker\bifrost-cache\paperless-scratch'
)

foreach ($dir in $allDirs) {
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        Write-Host "  Created: $dir" -ForegroundColor DarkGray
    } else {
        Write-Host "  Exists:  $dir" -ForegroundColor DarkGray
    }
}

# Shared on V:\
$vExists = $false
try { $vExists = Test-Path 'V:\' -ErrorAction SilentlyContinue } catch { }

if ($vExists) {
    foreach ($dir in @('V:\Documents', 'V:\rag-output', 'V:\sync-state')) {
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            Write-Host "  Created: $dir" -ForegroundColor DarkGray
        } else {
            Write-Host "  Exists:  $dir" -ForegroundColor DarkGray
        }
    }
} else {
    Write-Host '  V:\ not found -- skipping shared directories' -ForegroundColor Yellow
}

Write-Host '  Done.' -ForegroundColor Green

# ── Step 1: Check Ollama (native Windows) ──────────────────
Write-Host ""
Write-Host "[1/5] Checking Ollama (native)..." -ForegroundColor Yellow

$ollamaReady = $false
try {
    $null = Invoke-RestMethod -Uri 'http://localhost:11434/api/tags' -TimeoutSec 3 -ErrorAction SilentlyContinue
    $ollamaReady = $true
    Write-Host '  Ollama is running on localhost:11434' -ForegroundColor Green
} catch {
    Write-Host '  Ollama is NOT running.' -ForegroundColor Red
    Write-Host '  Start it in another terminal:' -ForegroundColor Yellow
    Write-Host '    ollama serve' -ForegroundColor White
    Write-Host '  Or:' -ForegroundColor Yellow
    Write-Host '    & "C:\Users\jhpri\AppData\Local\AMD\AI_Bundle\Ollama\ollama.exe" serve' -ForegroundColor White
    Write-Host '  Then re-run this script.' -ForegroundColor Yellow
}

# ── Step 2: Check Docker Desktop ──────────────────────────
Write-Host ""
Write-Host "[2/5] Checking Docker Desktop..." -ForegroundColor Yellow

$dockerOk = $false
try {
    $null = docker info 2>&1
    if ($LASTEXITCODE -eq 0) { $dockerOk = $true }
} catch { }

if ($dockerOk) {
    Write-Host '  Docker Desktop is running.' -ForegroundColor Green
} else {
    Write-Host '  ERROR: Docker Desktop is not running.' -ForegroundColor Red
    exit 1
}

# ── Step 3: Start compose stack ────────────────────────────
Write-Host ""
Write-Host "[3/5] Starting compose stack..." -ForegroundColor Yellow

docker compose --profile $Profile up -d
if ($LASTEXITCODE -eq 0) {
    Write-Host '  Containers started.' -ForegroundColor Green
} else {
    Write-Host '  WARNING: docker compose returned errors.' -ForegroundColor Red
}

# ── Step 4: Pull models (native Ollama) ────────────────────
Write-Host ""
Write-Host "[4/5] Pulling models..." -ForegroundColor Yellow

if ($ollamaReady) {
    Write-Host '  Pulling embedding model (nomic-embed-text)...'
    ollama pull nomic-embed-text

    if ($Profile -eq 'dev') {
        Write-Host '  Pulling chat model (llama3.1:8b)...'
        ollama pull llama3.1:8b
    } else {
        Write-Host '  Pulling lightweight chat model (phi3:mini)...'
        ollama pull phi3:mini
    }

    Write-Host '  Models pulled.' -ForegroundColor Green
} else {
    Write-Host '  Skipped -- Ollama not running. Start it and pull manually:' -ForegroundColor Yellow
    Write-Host '    ollama pull nomic-embed-text' -ForegroundColor White
    Write-Host '    ollama pull llama3.1:8b' -ForegroundColor White
}

# ── Step 5: Next steps ─────────────────────────────────────
Write-Host ""
Write-Host "[5/5] Next steps" -ForegroundColor Yellow
Write-Host '  -----------------------------------------------' -ForegroundColor DarkGray
Write-Host '  Paperless API token:'
Write-Host '    1. Open http://localhost:8000'
Write-Host '    2. Log in (admin / changeme)'
Write-Host '    3. Settings > API > Create Token'
Write-Host '    4. Paste into .env as PAPERLESS_API_TOKEN'
Write-Host "    5. docker compose --profile $Profile restart bridge" -ForegroundColor White
Write-Host '  -----------------------------------------------' -ForegroundColor DarkGray

Write-Host ""
Write-Host '  Services:' -ForegroundColor Cyan
Write-Host '  -----------------------------------------------' -ForegroundColor DarkGray
Write-Host '  Ollama (native):  http://localhost:11434'
Write-Host '  Paperless-ngx:    http://localhost:8000'
Write-Host '  Open WebUI:       http://localhost:3000'
Write-Host '  n8n:              http://localhost:5678'
Write-Host '  ntfy:             http://localhost:8090'
Write-Host '  Qdrant:           http://localhost:6333/dashboard'
Write-Host '  -----------------------------------------------' -ForegroundColor DarkGray

Write-Host ""
Write-Host '  IMPORTANT: Ollama must be running before containers start.' -ForegroundColor Yellow
Write-Host '  Docker containers reach it via host.docker.internal:11434' -ForegroundColor DarkGray

Write-Host ""
Write-Host '  Setup complete!' -ForegroundColor Green
Write-Host ""
