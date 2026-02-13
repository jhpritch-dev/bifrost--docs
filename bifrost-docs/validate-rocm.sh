#!/bin/bash
# ============================================================
# bifrost-docs — ROCm validation for RX 9070 (gfx1201)
# ============================================================
# Run AFTER: docker compose --profile dev up -d
# Tests that ROCm, Ollama, and GPU inference are working.
# ============================================================

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

CONTAINER="bifrost-docs-ollama"
PASS=0
FAIL=0

check() {
    local desc="$1"
    local cmd="$2"
    printf "  %-50s" "$desc"
    if eval "$cmd" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ PASS${NC}"
        ((PASS++))
    else
        echo -e "${RED}✗ FAIL${NC}"
        ((FAIL++))
    fi
}

echo "=========================================="
echo "  ROCm Validation — bifrost-docs"
echo "=========================================="
echo ""

# ── Step 1: Container running? ──
echo "[1/6] Container status"
check "Ollama container is running" \
    "docker inspect -f '{{.State.Running}}' $CONTAINER 2>/dev/null | grep true"

# ── Step 2: GPU devices visible? ──
echo ""
echo "[2/6] GPU device passthrough"
check "/dev/kfd exists in container" \
    "docker exec $CONTAINER test -e /dev/kfd"
check "/dev/dri exists in container" \
    "docker exec $CONTAINER test -d /dev/dri"

# ── Step 3: ROCm detects GPU? ──
echo ""
echo "[3/6] ROCm GPU detection"
GPU_INFO=$(docker exec $CONTAINER bash -c 'rocminfo 2>/dev/null | grep -A1 "Marketing Name"' 2>/dev/null || echo "")
if echo "$GPU_INFO" | grep -qi "9070\|gfx120"; then
    echo -e "  GPU detected:                                     ${GREEN}✓ PASS${NC}"
    echo "$GPU_INFO" | head -4 | sed 's/^/    /'
    ((PASS++))
else
    echo -e "  GPU detected:                                     ${RED}✗ FAIL${NC}"
    echo -e "    ${YELLOW}rocminfo did not find an RDNA4 GPU${NC}"
    echo -e "    ${YELLOW}Try: HSA_OVERRIDE_GFX_VERSION=12.0.1${NC}"
    ((FAIL++))
fi

# ── Step 4: Ollama sees GPU? ──
echo ""
echo "[4/6] Ollama GPU recognition"
OLLAMA_LOG=$(docker logs $CONTAINER 2>&1 | tail -50)
if echo "$OLLAMA_LOG" | grep -qi "rocm\|gfx120"; then
    echo -e "  Ollama ROCm backend loaded:                       ${GREEN}✓ PASS${NC}"
    echo "$OLLAMA_LOG" | grep -i "rocm\|gfx120\|gpu" | head -3 | sed 's/^/    /'
    ((PASS++))
else
    echo -e "  Ollama ROCm backend loaded:                       ${YELLOW}? CHECK${NC}"
    echo -e "    ${YELLOW}Could not confirm ROCm in logs — check manually:${NC}"
    echo -e "    ${YELLOW}docker logs $CONTAINER 2>&1 | grep -i rocm${NC}"
    ((FAIL++))
fi

# ── Step 5: Embedding model? ──
echo ""
echo "[5/6] Embedding model test"
# Try to pull if not already present
docker exec $CONTAINER ollama pull nomic-embed-text > /dev/null 2>&1 || true
EMBED_RESULT=$(curl -sf http://localhost:11434/api/embeddings \
    -d '{"model":"nomic-embed-text","prompt":"test bifrost embedding"}' 2>/dev/null || echo "")
if echo "$EMBED_RESULT" | grep -q "embedding"; then
    EMBED_DIM=$(echo "$EMBED_RESULT" | python3 -c "import sys,json; print(len(json.load(sys.stdin)['embedding']))" 2>/dev/null || echo "?")
    echo -e "  nomic-embed-text inference:                       ${GREEN}✓ PASS${NC} (dim=$EMBED_DIM)"
    ((PASS++))
else
    echo -e "  nomic-embed-text inference:                       ${RED}✗ FAIL${NC}"
    echo -e "    ${YELLOW}Model may still be downloading — retry in a minute${NC}"
    ((FAIL++))
fi

# ── Step 6: Chat model? ──
echo ""
echo "[6/6] Chat model test (optional)"
# Check if any chat model is available
MODELS=$(curl -sf http://localhost:11434/api/tags 2>/dev/null || echo "")
if echo "$MODELS" | grep -q "llama3\|mistral\|phi3\|qwen"; then
    CHAT_MODEL=$(echo "$MODELS" | python3 -c "
import sys,json
tags = json.load(sys.stdin).get('models',[])
for m in tags:
    n = m['name']
    if any(x in n for x in ['llama','mistral','phi','qwen']):
        print(n); break
" 2>/dev/null || echo "")

    if [ -n "$CHAT_MODEL" ]; then
        CHAT_RESULT=$(curl -sf http://localhost:11434/api/generate \
            -d "{\"model\":\"$CHAT_MODEL\",\"prompt\":\"Say hello in exactly 3 words\",\"stream\":false}" \
            2>/dev/null || echo "")
        if echo "$CHAT_RESULT" | grep -q "response"; then
            echo -e "  $CHAT_MODEL inference:              ${GREEN}✓ PASS${NC}"
            ((PASS++))
        else
            echo -e "  $CHAT_MODEL inference:              ${RED}✗ FAIL${NC}"
            ((FAIL++))
        fi
    fi
else
    echo -e "  No chat model pulled yet:                         ${YELLOW}⊘ SKIP${NC}"
    echo -e "    ${YELLOW}Run: docker exec $CONTAINER ollama pull llama3.1:8b${NC}"
fi

# ── Summary ──
echo ""
echo "=========================================="
echo -e "  Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
echo "=========================================="

if [ $FAIL -eq 0 ]; then
    echo -e "  ${GREEN}ROCm stack is working — ready for bifrost-docs!${NC}"
else
    echo -e "  ${YELLOW}See ROCM_SETUP.md for troubleshooting.${NC}"
fi
echo ""
