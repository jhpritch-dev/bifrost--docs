# ============================================================
# bifrost-docs — ROCm validation for RX 9070 (gfx1201)
# ============================================================
# Run AFTER: docker compose --profile dev up -d
# Tests that ROCm, Ollama, and GPU inference are working.
# ============================================================

$Container = "bifrost-docs-ollama"
$Pass = 0
$Fail = 0

function Test-Check {
    param(
        [string]$Description,
        [scriptblock]$Test
    )
    $desc = $Description.PadRight(50)
    try {
        $result = & $Test 2>$null
        if ($LASTEXITCODE -eq 0 -or $result) {
            Write-Host "  $desc" -NoNewline
            Write-Host "PASS" -ForegroundColor Green
            $script:Pass++
            return $true
        }
    } catch {}

    Write-Host "  $desc" -NoNewline
    Write-Host "FAIL" -ForegroundColor Red
    $script:Fail++
    return $false
}

Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  ROCm Validation - bifrost-docs" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# ── 1: Container running ───────────────────────────────────
Write-Host ""
Write-Host "[1/6] Container status" -ForegroundColor Yellow

Test-Check "Ollama container is running" {
    $state = docker inspect -f '{{.State.Running}}' $Container 2>$null
    if ($state -eq "true") { return $true } else { throw "not running" }
}

# ── 2: GPU devices ─────────────────────────────────────────
Write-Host ""
Write-Host "[2/6] GPU device passthrough" -ForegroundColor Yellow

Test-Check "/dev/kfd exists in container" {
    docker exec $Container test -e /dev/kfd
    if ($LASTEXITCODE -eq 0) { return $true } else { throw "missing" }
}

Test-Check "/dev/dri exists in container" {
    docker exec $Container test -d /dev/dri
    if ($LASTEXITCODE -eq 0) { return $true } else { throw "missing" }
}

# ── 3: ROCm GPU detection ──────────────────────────────────
Write-Host ""
Write-Host "[3/6] ROCm GPU detection" -ForegroundColor Yellow

$gpuInfo = docker exec $Container bash -c 'rocminfo 2>/dev/null | grep -A2 "Marketing Name"' 2>$null
if ($gpuInfo -match "9070|gfx120") {
    Write-Host "  GPU detected:                                   " -NoNewline
    Write-Host "PASS" -ForegroundColor Green
    $gpuInfo | Select-Object -First 3 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
    $Pass++
} else {
    Write-Host "  GPU detected:                                   " -NoNewline
    Write-Host "FAIL" -ForegroundColor Red
    Write-Host "    rocminfo did not find an RDNA4 GPU" -ForegroundColor Yellow
    Write-Host "    Try adding HSA_OVERRIDE_GFX_VERSION=12.0.1 to compose" -ForegroundColor Yellow
    $Fail++
}

# ── 4: Ollama sees GPU ─────────────────────────────────────
Write-Host ""
Write-Host "[4/6] Ollama GPU recognition" -ForegroundColor Yellow

$logs = docker logs $Container 2>&1 | Select-Object -Last 50
$rocmLines = $logs | Where-Object { $_ -match "rocm|gfx120|gpu" }

if ($rocmLines) {
    Write-Host "  Ollama ROCm backend loaded:                     " -NoNewline
    Write-Host "PASS" -ForegroundColor Green
    $rocmLines | Select-Object -First 3 | ForEach-Object {
        Write-Host "    $_" -ForegroundColor DarkGray
    }
    $Pass++
} else {
    Write-Host "  Ollama ROCm backend loaded:                     " -NoNewline
    Write-Host "CHECK" -ForegroundColor Yellow
    Write-Host "    Could not confirm ROCm in logs" -ForegroundColor Yellow
    Write-Host "    Run: docker logs $Container 2>&1 | Select-String rocm" -ForegroundColor Yellow
    $Fail++
}

# ── 5: Embedding model ─────────────────────────────────────
Write-Host ""
Write-Host "[5/6] Embedding model test" -ForegroundColor Yellow

# Pull if needed
docker exec $Container ollama pull nomic-embed-text 2>$null | Out-Null

try {
    $body = '{"model":"nomic-embed-text","prompt":"test bifrost embedding"}'
    $embedResult = Invoke-RestMethod -Uri "http://localhost:11434/api/embeddings" `
        -Method Post -Body $body -ContentType "application/json" -TimeoutSec 30

    if ($embedResult.embedding) {
        $dim = $embedResult.embedding.Count
        Write-Host "  nomic-embed-text inference:                      " -NoNewline
        Write-Host "PASS (dim=$dim)" -ForegroundColor Green
        $Pass++
    } else { throw "no embedding" }
} catch {
    Write-Host "  nomic-embed-text inference:                      " -NoNewline
    Write-Host "FAIL" -ForegroundColor Red
    Write-Host "    Model may still be downloading — retry in a minute" -ForegroundColor Yellow
    $Fail++
}

# ── 6: Chat model ──────────────────────────────────────────
Write-Host ""
Write-Host "[6/6] Chat model test" -ForegroundColor Yellow

try {
    $tags = Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 5
    $chatModel = $tags.models | Where-Object {
        $_.name -match "llama|mistral|phi|qwen"
    } | Select-Object -First 1

    if ($chatModel) {
        $body = @{
            model  = $chatModel.name
            prompt = "Say hello in exactly 3 words"
            stream = $false
        } | ConvertTo-Json

        $chatResult = Invoke-RestMethod -Uri "http://localhost:11434/api/generate" `
            -Method Post -Body $body -ContentType "application/json" -TimeoutSec 60

        if ($chatResult.response) {
            Write-Host "  $($chatModel.name) inference:    " -NoNewline
            Write-Host "PASS" -ForegroundColor Green
            Write-Host "    Response: $($chatResult.response.Trim().Substring(0, [Math]::Min(60, $chatResult.response.Trim().Length)))..." -ForegroundColor DarkGray
            $Pass++
        } else { throw "no response" }
    } else {
        Write-Host "  No chat model pulled yet:                       " -NoNewline
        Write-Host "SKIP" -ForegroundColor Yellow
        Write-Host "    Run: docker exec $Container ollama pull llama3.1:8b" -ForegroundColor Yellow
    }
} catch {
    Write-Host "  Chat model inference:                            " -NoNewline
    Write-Host "FAIL" -ForegroundColor Red
    $Fail++
}

# ── 7: Cache drive check ───────────────────────────────────
Write-Host ""
Write-Host "[Bonus] Cache drive status" -ForegroundColor Yellow

$cacheDir = "W:\bifrost-cache\ollama"
if (Test-Path $cacheDir) {
    $size = (Get-ChildItem $cacheDir -Recurse -ErrorAction SilentlyContinue |
        Measure-Object -Property Length -Sum).Sum
    $sizeGB = [math]::Round($size / 1GB, 2)
    Write-Host "  W:\bifrost-cache\ollama — ${sizeGB} GB used" -ForegroundColor DarkGray
} else {
    Write-Host "  W:\bifrost-cache\ollama — not found" -ForegroundColor Yellow
    Write-Host "    Run setup.ps1 first to create directories" -ForegroundColor Yellow
}

# ── Summary ─────────────────────────────────────────────────
Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  Results: " -NoNewline
Write-Host "$Pass passed" -ForegroundColor Green -NoNewline
Write-Host ", " -NoNewline
Write-Host "$Fail failed" -ForegroundColor $(if ($Fail -eq 0) { "Green" } else { "Red" })
Write-Host "==========================================" -ForegroundColor Cyan

if ($Fail -eq 0) {
    Write-Host "  ROCm stack is working — ready for bifrost-docs!" -ForegroundColor Green
} else {
    Write-Host "  See ROCM_SETUP.md for troubleshooting." -ForegroundColor Yellow
}
Write-Host ""
