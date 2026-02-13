#!/bin/bash
# ============================================================
# bifrost-docs — First-run setup helper
# ============================================================
# Run after: docker compose --profile <dev|prod> up -d
# This script pulls models and prints next steps.
# ============================================================

set -e

PROFILE="${1:-dev}"
echo "=========================================="
echo "  bifrost-docs setup (profile: $PROFILE)"
echo "=========================================="

# Wait for Ollama to be ready
echo ""
echo "[1/4] Waiting for Ollama..."
for i in $(seq 1 30); do
    if curl -sf http://localhost:11434/api/tags > /dev/null 2>&1; then
        echo "  ✓ Ollama is ready"
        break
    fi
    sleep 2
done

# Pull models
echo ""
echo "[2/4] Pulling models..."

echo "  Pulling embedding model (nomic-embed-text)..."
docker exec bifrost-docs-ollama ollama pull nomic-embed-text

if [ "$PROFILE" = "dev" ]; then
    echo "  Pulling chat model (llama3.1:8b)..."
    docker exec bifrost-docs-ollama ollama pull llama3.1:8b
else
    echo "  Pulling lightweight chat model (phi3:mini)..."
    docker exec bifrost-docs-ollama ollama pull phi3:mini
fi

# Reminder about Paperless API token
echo ""
echo "[3/4] Paperless-ngx API token"
echo "  ──────────────────────────────────────────"
echo "  1. Open http://localhost:8000"
echo "  2. Log in with credentials from .env"
echo "  3. Go to Settings → API → Create Token"
echo "  4. Copy the token into .env:"
echo "     PAPERLESS_API_TOKEN=your-token-here"
echo "  5. Restart the bridge:"
echo "     docker compose --profile $PROFILE restart bridge"
echo "  ──────────────────────────────────────────"

# Print service URLs
echo ""
echo "[4/4] Services are running at:"
echo "  ──────────────────────────────────────────"
echo "  Paperless-ngx:  http://localhost:8000"
echo "  Open WebUI:     http://localhost:3000"
echo "  n8n:            http://localhost:5678"
echo "  ntfy:           http://localhost:8090"
echo "  Qdrant:         http://localhost:6333/dashboard"
echo "  Ollama:         http://localhost:11434"
echo "  ──────────────────────────────────────────"

echo ""
echo "Drop documents into: consume/"
echo "The bridge will automatically embed them once the API token is set."
echo ""
echo "Setup complete!"
