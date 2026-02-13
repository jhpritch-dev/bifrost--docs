# bifrost-docs

A fully self-hosted household document RAG (Retrieval-Augmented Generation) system. Drop a PDF, ask questions in natural language, get answers grounded in your actual documents — all running locally with zero cloud dependencies.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  Open WebUI (:3000)         Ollama (native, :11434)             │
│  Chat + RAG tool ◄─────────► llama3.1:8b (chat)                │
│       │                      nomic-embed-text (embeddings)      │
│       │                      AMD RX 9070 GPU acceleration       │
│       ▼                                    ▲                    │
│  Qdrant (:6333)                            │                    │
│  Vector DB ◄──── Bridge Service ───────────┘                    │
│       ▲          (60s poll, chunk, embed)                       │
│       │                    │                                    │
│       │          Paperless-ngx (:8000)                          │
│       │          OCR + classify + archive                       │
│       │               │        │                                │
│       │          PostgreSQL  Redis                              │
│       │                                                         │
│  n8n (:5678) ──► ntfy (:8090)                                  │
│  Workflow          Push                                         │
│  automation        notifications                                │
└─────────────────────────────────────────────────────────────────┘
```

## Pipeline

1. **Ingest** — Drop a PDF/DOCX/ODT into Paperless-ngx (web UI or consume folder)
2. **OCR** — Paperless extracts text, classifies, and archives the document
3. **Bridge** — Custom Python service polls Paperless every 60s for new documents
4. **Chunk** — Bridge splits document text into overlapping word-based chunks
5. **Embed** — Each chunk is sent to Ollama (nomic-embed-text) for vector embeddings
6. **Store** — Vectors + metadata are upserted into Qdrant
7. **Query** — Open WebUI uses a custom tool to semantic-search Qdrant and feed context to the chat model

## Stack

| Service | Image | Purpose |
|---------|-------|---------|
| **Ollama** | Native Windows (AMD AI Suite) | LLM inference — chat + embeddings on GPU |
| **Paperless-ngx** | ghcr.io/paperless-ngx/paperless-ngx | Document OCR, classification, archive |
| **Qdrant** | qdrant/qdrant | Vector database for semantic search |
| **Open WebUI** | ghcr.io/open-webui/open-webui | Chat interface with RAG tool |
| **Bridge** | Custom Python (built from `./bridge`) | Paperless → Ollama → Qdrant sync |
| **n8n** | n8nio/n8n | Workflow automation (bill reminders) |
| **ntfy** | binwiederhier/ntfy | Push notifications |
| **PostgreSQL** | postgres:16-alpine | Paperless database |
| **Redis** | redis:7-alpine | Paperless cache/broker |

## Hardware

**Development Workstation:**
- CPU: AMD Ryzen 9 3950X (16C/32T)
- GPU: AMD RX 9070 16GB VRAM (RDNA 4)
- RAM: 64GB DDR4
- Storage: 2TB NVMe SSD
- OS: Windows 11 Pro, Docker Desktop (WSL2)

**Production Server (bifrost):**
- APU: AMD 5800G
- RAM: 32GB
- Existing services: Ollama, Paperless, Home Assistant, Frigate, Immich

## Quick Start

### Prerequisites
- Windows 11 Pro with Docker Desktop (WSL2 backend)
- [Ollama](https://ollama.com) installed natively (or via AMD AI Suite)
- Network drive V:\ mapped (optional — for server sync)

### Setup

```powershell
# 1. Clone and configure
git clone https://github.com/jhpritch-dev/bifrost-docs.git
cd bifrost-docs
cp .env.example .env
# Edit .env — set passwords, paths, and PAPERLESS_API_TOKEN (after step 3)

# 2. Start Ollama (in a separate terminal)
ollama serve

# 3. Run setup
.\setup.ps1 -Profile dev

# 4. Generate Paperless API token
#    Open http://localhost:8000 → log in → username menu → My Profile → Auth Token
#    Copy token into .env as PAPERLESS_API_TOKEN

# 5. Restart bridge to pick up token
docker compose --profile dev restart bridge

# 6. Install the Qdrant search tool in Open WebUI
#    Open http://localhost:3000 → Workspace → Tools → "+"
#    Paste contents of open-webui-tools/qdrant_search_tool.py → Save

# 7. Upload a document to Paperless, wait 60s, then chat!
```

### Services

| Service | URL |
|---------|-----|
| Paperless-ngx | http://localhost:8000 |
| Open WebUI | http://localhost:3000 |
| Qdrant Dashboard | http://localhost:6333/dashboard |
| n8n | http://localhost:5678 |
| ntfy | http://localhost:8090 |
| Ollama API | http://localhost:11434 |

## Storage Layout

```
D:\Docker\bifrost-docs\          Config + persistent DB data
  ├── data\
  │   ├── postgres\              PostgreSQL data
  │   ├── redis\                 Redis data
  │   ├── paperless\             Paperless internal data
  │   ├── n8n\                   Workflow definitions
  │   └── ntfy\                  Notification data
  ├── export\                    Paperless export archive
  └── media\                     Paperless media storage

D:\Docker\bifrost-cache\         Models, vectors, scratch
  ├── qdrant\                    Vector storage
  ├── open-webui\                WebUI state
  └── paperless-scratch\         OCR temp files

V:\ (network drive, optional)   Shared with production server
  ├── Documents\                 Drop documents here for Paperless
  ├── rag-output\                Bridge JSON sidecars
  └── sync-state\                Bridge sync tracking
```

## Bridge Service

The bridge (`bridge/bridge.py`) is the glue between Paperless and the vector database:

- Polls Paperless API for new/updated documents
- Chunks text into configurable word-size segments with overlap
- Generates embeddings via Ollama's nomic-embed-text model
- Upserts vectors + metadata into Qdrant
- Tracks sync state to prevent duplicate processing
- Writes JSON sidecars for cross-system visibility

Configuration via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `BRIDGE_POLL_INTERVAL` | 60 | Seconds between sync cycles |
| `BRIDGE_CHUNK_SIZE` | 512 | Words per chunk |
| `BRIDGE_CHUNK_OVERLAP` | 50 | Overlapping words between chunks |

## Open WebUI RAG Tool

The custom search tool (`open-webui-tools/qdrant_search_tool.py`) enables document-aware chat:

1. User asks a question in Open WebUI
2. llama3.1:8b calls the search tool
3. Tool generates a query embedding via Ollama
4. Queries Qdrant for the top-5 most relevant document chunks
5. Returns formatted excerpts with source metadata
6. Model synthesizes an answer grounded in the retrieved context

Install via: Workspace → Tools → "+" → paste code → Save.
Enable per-chat via the Integrations button in the message bar.

## GPU Notes

Ollama runs **natively on Windows** (not in Docker) for direct AMD GPU access via the AMD AI Suite drivers. Docker Desktop's WSL2 backend does not support ROCm GPU passthrough (`/dev/kfd` does not exist in WSL2).

Docker containers reach the host Ollama via `host.docker.internal:11434`.

Expected performance on RX 9070 (16GB VRAM):
- llama3.1:8b Q4_K_M: ~40-60 tokens/s, ~5.5GB VRAM
- nomic-embed-text: ~70-90 tokens/s, ~300MB VRAM
- Both models run simultaneously with headroom to spare

## Profiles

- **dev** — Full stack on workstation with GPU-accelerated Ollama
- **prod** — Lean deployment for the bifrost server (reuses existing Ollama/Paperless instances)

```powershell
docker compose --profile dev up -d    # Workstation
docker compose --profile prod up -d   # Server
```

## File Exclusions

Paperless is configured to ignore non-document files:
`.lrcat`, `.jpg`, `.jpeg`, `.mp3`, `.mp4`, `.wav`, `.png`, `.gif`, `.bmp`, `.tiff`, `.avi`, `.mkv`, `.flac`, `.aac`, `.wma`, `.m4a`, `.mov`

Supported formats: PDF, DOCX, DOC, ODT (anything Paperless-ngx can OCR).

## License

MIT
