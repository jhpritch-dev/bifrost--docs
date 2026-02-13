# ============================================================
# bifrost-docs — Management helpers (PowerShell)
# ============================================================
# Dot-source this file:  . .\helpers.ps1
# Then use the functions below.
# ============================================================

$BifrostProfile = "dev"  # Change to "prod" for server deployment

# ── Compose shortcuts ──────────────────────────────────────

function Start-Bifrost {
    Write-Host "Starting bifrost-docs ($BifrostProfile)..." -ForegroundColor Cyan
    docker compose --profile $BifrostProfile up -d
}

function Stop-Bifrost {
    Write-Host "Stopping bifrost-docs ($BifrostProfile)..." -ForegroundColor Cyan
    docker compose --profile $BifrostProfile down
}

function Restart-Bifrost {
    Write-Host "Restarting bifrost-docs ($BifrostProfile)..." -ForegroundColor Cyan
    docker compose --profile $BifrostProfile restart
}

function Get-BifrostLogs {
    param(
        [string]$Service = "ollama",
        [int]$Lines = 50
    )
    $container = "bifrost-docs-$Service"
    docker logs --tail $Lines -f $container
}

# ── Ollama shortcuts ──────────────────────────────────────

function Invoke-OllamaChat {
    param(
        [string]$Prompt,
        [string]$Model = "llama3.1:8b"
    )
    $body = @{
        model  = $Model
        prompt = $Prompt
        stream = $false
    } | ConvertTo-Json

    $result = Invoke-RestMethod -Uri "http://localhost:11434/api/generate" `
        -Method Post -Body $body -ContentType "application/json" -TimeoutSec 120
    return $result.response
}

function Get-OllamaModels {
    $tags = Invoke-RestMethod -Uri "http://localhost:11434/api/tags"
    $tags.models | Format-Table name, @{
        Label = "Size (GB)"
        Expression = { [math]::Round($_.size / 1GB, 2) }
    }, modified_at
}

function Install-OllamaModel {
    param([string]$Model)
    Write-Host "Pulling $Model..." -ForegroundColor Cyan
    docker exec bifrost-docs-ollama ollama pull $Model
}

# ── RAG / Bridge shortcuts ─────────────────────────────────

function Get-BridgeStatus {
    $logs = docker logs bifrost-docs-bridge --tail 20 2>&1
    $logs | ForEach-Object {
        if ($_ -match "error|Error|ERROR") {
            Write-Host $_ -ForegroundColor Red
        } elseif ($_ -match "Sync cycle complete|Upserted") {
            Write-Host $_ -ForegroundColor Green
        } else {
            Write-Host $_ -ForegroundColor DarkGray
        }
    }
}

function Get-RagDocuments {
    $outputDir = "V:\rag-output"
    if (Test-Path $outputDir) {
        $files = Get-ChildItem $outputDir -Filter "doc_*.json"
        Write-Host "RAG processed documents: $($files.Count)" -ForegroundColor Cyan
        $files | ForEach-Object {
            $doc = Get-Content $_.FullName | ConvertFrom-Json
            [PSCustomObject]@{
                DocID     = $doc.doc_id
                Title     = $doc.title
                Chunks    = $doc.chunk_count
                Processed = $doc.processed_at
            }
        } | Format-Table -AutoSize
    } else {
        Write-Host "No RAG output directory found at $outputDir" -ForegroundColor Yellow
    }
}

# ── Cache management ───────────────────────────────────────

function Get-CacheSize {
    $paths = @{
        "Ollama models"     = "W:\bifrost-cache\ollama"
        "Qdrant vectors"    = "W:\bifrost-cache\qdrant"
        "Open WebUI"        = "W:\bifrost-cache\open-webui"
        "Paperless scratch" = "W:\bifrost-cache\paperless-scratch"
    }

    Write-Host ""
    Write-Host "Cache usage (W:\bifrost-cache\):" -ForegroundColor Cyan
    Write-Host "──────────────────────────────────────" -ForegroundColor DarkGray

    $totalSize = 0
    foreach ($item in $paths.GetEnumerator()) {
        if (Test-Path $item.Value) {
            $size = (Get-ChildItem $item.Value -Recurse -ErrorAction SilentlyContinue |
                Measure-Object -Property Length -Sum).Sum
            $sizeGB = [math]::Round($size / 1GB, 2)
            $totalSize += $size
            Write-Host ("  {0,-22} {1,8} GB" -f $item.Key, $sizeGB)
        } else {
            Write-Host ("  {0,-22} {1,>8}" -f $item.Key, "N/A") -ForegroundColor DarkGray
        }
    }

    Write-Host "──────────────────────────────────────" -ForegroundColor DarkGray
    Write-Host ("  {0,-22} {1,8} GB" -f "TOTAL", [math]::Round($totalSize / 1GB, 2)) -ForegroundColor Cyan
    Write-Host ""
}

function Clear-PaperlessScratch {
    $scratchDir = "W:\bifrost-cache\paperless-scratch"
    if (Test-Path $scratchDir) {
        $size = (Get-ChildItem $scratchDir -Recurse -ErrorAction SilentlyContinue |
            Measure-Object -Property Length -Sum).Sum
        $sizeGB = [math]::Round($size / 1GB, 2)
        Write-Host "Clearing $sizeGB GB from Paperless scratch cache..." -ForegroundColor Yellow
        Get-ChildItem $scratchDir -Recurse | Remove-Item -Recurse -Force
        Write-Host "Done." -ForegroundColor Green
    }
}

# ── Docker Desktop drive access check ──────────────────────

function Test-DriveAccess {
    $drives = @(
        @{ Path = "D:\Docker\bifrost-docs"; Role = "Config + DB" }
        @{ Path = "V:\";                    Role = "Documents (shared)" }
        @{ Path = "W:\bifrost-cache";       Role = "Cache (SSDs)" }
    )

    Write-Host ""
    Write-Host "Drive accessibility:" -ForegroundColor Cyan
    foreach ($d in $drives) {
        $exists = Test-Path $d.Path
        $color = if ($exists) { "Green" } else { "Red" }
        $status = if ($exists) { "OK" } else { "NOT FOUND" }
        Write-Host ("  {0,-30} [{1}] {2}" -f $d.Path, $d.Role, $status) -ForegroundColor $color
    }

    Write-Host ""
    Write-Host "  If a network drive isn't accessible:" -ForegroundColor Yellow
    Write-Host "  - Ensure it's mapped persistently (not per-session)" -ForegroundColor DarkGray
    Write-Host "  - net use V: \\server\share /persistent:yes" -ForegroundColor DarkGray
    Write-Host "  - Docker Desktop > Settings > Resources > File Sharing" -ForegroundColor DarkGray
    Write-Host ""
}

# ── Print available commands ───────────────────────────────

function Show-BifrostHelp {
    Write-Host ""
    Write-Host "bifrost-docs helpers:" -ForegroundColor Cyan
    Write-Host "──────────────────────────────────────────────" -ForegroundColor DarkGray
    Write-Host "  Start-Bifrost              Start all services"
    Write-Host "  Stop-Bifrost               Stop all services"
    Write-Host "  Restart-Bifrost            Restart all services"
    Write-Host "  Get-BifrostLogs [service]  Tail container logs"
    Write-Host ""
    Write-Host "  Invoke-OllamaChat 'prompt' Chat with the LLM"
    Write-Host "  Get-OllamaModels           List pulled models"
    Write-Host "  Install-OllamaModel 'name' Pull a new model"
    Write-Host ""
    Write-Host "  Get-BridgeStatus           Show bridge sync logs"
    Write-Host "  Get-RagDocuments           List processed docs"
    Write-Host ""
    Write-Host "  Get-CacheSize              Cache disk usage"
    Write-Host "  Clear-PaperlessScratch     Clear OCR temp files"
    Write-Host "  Test-DriveAccess           Verify D: V: W: access"
    Write-Host "──────────────────────────────────────────────" -ForegroundColor DarkGray
    Write-Host ""
}

Write-Host "bifrost-docs helpers loaded. Run " -NoNewline -ForegroundColor DarkGray
Write-Host "Show-BifrostHelp" -NoNewline -ForegroundColor Cyan
Write-Host " for commands." -ForegroundColor DarkGray
