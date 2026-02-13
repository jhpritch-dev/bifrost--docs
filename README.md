# bifrost-docs

Household document RAG system. Monitors a folder for documents, OCRs and classifies them via Paperless-ngx, generates vector embeddings via Ollama, and provides semantic search and AI chat through Open WebUI.

## Architecture

```
V:\ (network drive — shared between workstation and server)
├── Documents/        ← Raw incoming docs (Paperless watches this)
├── rag-output/       ← Bridge writes JSON sidecars per document
└── sync-state/       ← Bridge tracks what's been processed

Dev workstation processes docs → writes to V:\ → server sees results
```

```
V:\Documents/  ──→  Paperless-ngx  ──→  Bridge  ──→  Qdrant (vectors)
                    (OCR + classify)    (chunk     ──→  Ollama (embeddings)
                                         + embed)     ──→  V:\rag-output\ (JSON)
                                           │
                                           ├──→  n8n (date extraction → reminders)
                                           └──→  ntfy (push notifications)

User  ──→  Open WebUI  ──→  Qdrant (similarity search)
                        ──→  Ollama (chat model)
```

## Profiles

| Profile | Target | Ollama | GPU | Notes |
|---------|--------|--------|-----|-------|
| `dev` | Workstation (3950X/9070/64GB) | ROCm, large models | AMD ROCm | Full experimentation stack |
| `prod` | Server (5800G/32GB) | CPU-only, small models | None | Lean 24/7 runtime, ~6-7GB RAM |

## Quick Start (PowerShell)

```powershell
# 1. Clone / copy to D:\Docker\bifrost-docs\
# 2. Edit .env — change passwords and timezone

# 3. Create directories and start (dev workstation)
.\setup.ps1 -Profile dev
docker compose --profile dev up -d

# 4. Or start (production server — uses bash)
# bash setup.sh prod
# docker compose --profile prod up -d

# 5. Validate ROCm + GPU
.\validate-rocm.ps1

# 6. Generate Paperless API token (see setup output)
# 7. Add token to .env → restart bridge
docker compose --profile dev restart bridge

# 8. Load helper functions
. .\helpers.ps1
Show-BifrostHelp
```

## Storage Layout

```
D:\Docker\bifrost-docs\    Local NVMe — config, DB, persistent state
V:\                        Network — shared documents and RAG output
W:\bifrost-cache\          Spanned SSDs — models, vectors, scratch
```

| Drive | Contents | Characteristics |
|-------|----------|-----------------|
| D:\ | PostgreSQL, Redis, n8n, ntfy, Paperless DB, compose config | Small, persistent, critical |
| V:\ | Documents/, rag-output/, sync-state/ | Shared with server, network speed |
| W:\ | Ollama models, Qdrant vectors, Open WebUI, Paperless OCR scratch | Large, fast, expendable |

## Services

| Service | Port | Purpose |
|---------|------|---------|
| Paperless-ngx | 8000 | Document OCR, classification, archive |
| Open WebUI | 3000 | Chat interface with RAG |
| n8n | 5678 | Workflow automation (reminders, extraction) |
| ntfy | 8090 | Push notifications |
| Qdrant | 6333 | Vector database |
| Ollama | 11434 | LLM + embedding serving |
| PostgreSQL | (internal) | Paperless database |
| Redis | (internal) | Paperless task queue |

## Directory Structure

```
D:\Docker\bifrost-docs\          (local NVMe — config + persistent data)
├── docker-compose.yml
├── .env
├── setup.ps1                    ← First-run setup (PowerShell)
├── validate-rocm.ps1            ← ROCm GPU validation (PowerShell)
├── helpers.ps1                  ← Management helper functions
├── Dockerfile.ollama-rocm-fix   ← Patched Ollama image for gfx1201
├── ROCM_SETUP.md                ← ROCm troubleshooting guide
├── export/                      ← Paperless exports
├── media/                       ← Paperless media
├── bridge/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── bridge.py
└── data/                        ← Persistent DB state
    ├── postgres/
    ├── redis/
    ├── paperless/
    ├── n8n/
    └── ntfy/

V:\                              (network drive — shared with server)
├── Documents/                   ← Drop docs here (Paperless consume)
├── rag-output/                  ← JSON sidecars per processed doc
│   ├── doc_1.json
│   └── ...
└── sync-state/                  ← Bridge state (prevents re-processing)
    └── last_sync.json

W:\bifrost-cache\                (spanned SSDs — fast, expendable)
├── ollama/                      ← LLM models (4-10 GB each)
├── qdrant/                      ← Vector embeddings
├── open-webui/                  ← WebUI session data
└── paperless-scratch/           ← OCR temp files during processing
```

## Bridge Service

The bridge polls Paperless-ngx for new/updated documents, chunks the text, generates embeddings via Ollama, and stores them in Qdrant. It tracks sync state to avoid reprocessing unchanged documents.

Configuration via environment variables in `.env`:
- `BRIDGE_POLL_INTERVAL` — seconds between sync cycles (default: 60)
- `BRIDGE_CHUNK_SIZE` — words per chunk (default: 512)
- `BRIDGE_CHUNK_OVERLAP` — overlap words between chunks (default: 50)

## Roadmap

- [ ] n8n workflows for bill due-date extraction and ntfy reminders
- [ ] Open WebUI RAG pipeline connected to Qdrant
- [ ] Voice interface (faster-whisper + Piper TTS)
- [ ] Custom bridge API for direct RAG queries
