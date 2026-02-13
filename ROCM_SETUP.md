# ROCm Setup Guide — RX 9070 + Docker Desktop (WSL2)

## Platform

- **OS:** Windows 11 Pro 64-bit
- **Shell:** PowerShell
- **Docker:** Docker Desktop with WSL2 backend
- **GPU:** AMD RX 9070 (gfx1201 / RDNA4 / Navi 48)
- **Drives:** D:\ (local), V:\ (network), W:\ (spanned SSDs cache)

## Docker Desktop File Sharing

Docker Desktop needs access to your mapped network drives. In Docker Desktop:

1. **Settings → Resources → File Sharing** — add `V:\` and `W:\` if not
   already shared
2. **Settings → General** → Confirm "Use the WSL2 based engine" is checked
3. **Settings → Resources → WSL Integration** → Enable for your Ubuntu distro

> **Mapped network drives:** Docker Desktop accesses drives through WSL2.
> Mapped drives (V:, W:) must be available to the Docker process. If they're
> mapped per-user-session, they may not persist after logout. Use persistent
> mapping:
> ```powershell
> net use V: \\server\share /persistent:yes
> net use W: \\server\cache /persistent:yes
> ```

## Current State (Feb 2025)

The RX 9070 is `gfx1201` (RDNA4). ROCm support has landed across the stack:

| Component | RDNA4 Status | Notes |
|-----------|-------------|-------|
| ROCm 6.4.1+ | ✅ Official | First release with formal gfx1200/1201 support |
| ROCm 7.2 | ✅ Official | Latest, includes WSL2 support for RDNA4 |
| Ollama `:rocm` | ⚠️ Works with caveats | Known TensileLibrary path issue (workaround below) |
| llama.cpp HIP | ✅ Works | Target `gfx1201` directly |
| PyTorch ROCm | ✅ Works | Via ROCm 6.4.1+ or 7.x |

**Key caveat:** Some Ollama `:rocm` Docker image versions have a bug where
`hipblaslt` looks for `TensileLibrary_lazy_gfx1201.dat` in the wrong directory.
The file exists but under `rocblas/library/` instead of `hipblaslt/library/`.
This causes errors but inference still runs — just slower (falls back to
non-optimized paths). A symlink fix is included below.

---

## Prerequisites

### 1. Windows: Install AMD Adrenalin with WSL2 Support

Download and install the latest AMD Adrenalin driver that includes WSL2
ROCm support:

- **AMD Software: Adrenalin Edition 26.1.1 for WSL2** (or newer)
- https://www.amd.com/en/support

> The Windows-side driver provides the GPU kernel interface that WSL2
> passes through to Linux containers. Without the WSL-compatible driver,
> `/dev/kfd` and `/dev/dri` won't be visible inside WSL.

After installing, **restart your system**.

### 2. WSL2: Verify GPU Visibility

Open a WSL2 terminal (Ubuntu):

```bash
# Check the GPU is visible
ls -la /dev/kfd /dev/dri/render*

# You should see:
#   /dev/kfd
#   /dev/dri/renderD128
```

If `/dev/kfd` doesn't exist, the Adrenalin driver doesn't have WSL2
support or needs a reboot.

### 3. Docker Desktop: Enable WSL2 Backend

In Docker Desktop settings:
- **General** → Use the WSL2 based engine ✅
- **Resources → WSL Integration** → Enable for your Ubuntu distro ✅

---

## Option A: Ollama ROCm Docker (Recommended — Simplest)

This is what multiple users have confirmed working with the 9070/9070 XT.

### Quick Test

```bash
docker run -d \
  --device /dev/kfd \
  --device /dev/dri \
  -v ollama-test:/root/.ollama \
  -p 11434:11434 \
  --name ollama-test \
  ollama/ollama:rocm
```

Verify GPU detection:

```bash
# Wait a few seconds for startup, then:
docker logs ollama-test 2>&1 | head -30

# Look for lines like:
#   msg="inference compute" ...  library=rocm variant=gfx1201
#   msg="AMD GPU detected"
```

If you see `failed to finish discovery before timeout`, see
**Troubleshooting** below.

Pull a model and test:

```bash
docker exec ollama-test ollama pull nomic-embed-text
docker exec ollama-test ollama pull llama3.1:8b

# Quick inference test
curl http://localhost:11434/api/generate \
  -d '{"model":"llama3.1:8b","prompt":"Hello","stream":false}'
```

### Clean Up Test Container

```bash
docker stop ollama-test && docker rm ollama-test
docker volume rm ollama-test
```

---

## Option B: Custom Ollama Image with TensileLibrary Fix

If you hit the `TensileLibrary_lazy_gfx1201.dat` error in standard
`ollama:rocm`, build a patched image:

### `Dockerfile.ollama-rocm-fix`

```dockerfile
FROM ollama/ollama:rocm

# Fix: symlink TensileLibrary files for gfx1201 from rocblas → hipblaslt
# The gfx1201 .dat files exist under rocblas/library/ but hipblaslt
# looks for them under hipblaslt/library/
RUN mkdir -p /usr/lib/ollama/rocm/hipblaslt/library && \
    for f in /usr/lib/ollama/rocm/rocblas/library/TensileLibrary*gfx1201*; do \
      [ -f "$f" ] && ln -sf "$f" /usr/lib/ollama/rocm/hipblaslt/library/$(basename "$f"); \
    done || true
```

Build it:

```bash
cd D:\Docker\bifrost-docs
docker build -f Dockerfile.ollama-rocm-fix -t bifrost-ollama-rocm .
```

---

## Option C: Install ROCm in WSL2 Directly (For Non-Docker Testing)

If you want to verify ROCm works at the system level before Docker:

```bash
# Inside WSL2 Ubuntu 24.04
sudo apt update
wget https://repo.radeon.com/amdgpu-install/7.2/ubuntu/noble/amdgpu-install_7.2.70200-1_all.deb
sudo apt install ./amdgpu-install_7.2.70200-1_all.deb

# Install ROCm for WSL (no kernel driver — Windows handles that)
sudo amdgpu-install --usecase=rocm --no-dkms

# Verify
rocminfo | grep -A2 "Agent 2"
# Should show:  Name: gfx1201
#               Marketing Name: AMD Radeon RX 9070
```

---

## Integration with bifrost-docs Compose

### Updated `ollama-dev` Service

The compose file's `ollama-dev` service needs these adjustments for
Windows/WSL2 (the Linux `/dev/kfd` + `/dev/dri` device passthrough works
the same way through Docker Desktop's WSL2 backend):

```yaml
  ollama-dev:
    image: ollama/ollama:rocm
    # Or use the patched image:
    # image: bifrost-ollama-rocm
    container_name: bifrost-docs-ollama
    hostname: ollama
    restart: unless-stopped
    profiles: ["dev"]
    ports:
      - "11434:11434"
    volumes:
      - ollama-data:/root/.ollama
    networks:
      - bifrost-docs
    devices:
      - /dev/kfd:/dev/kfd
      - /dev/dri:/dev/dri
    environment:
      # Usually not needed for gfx1201 — try without first.
      # Uncomment ONLY if GPU isn't detected:
      # - HSA_OVERRIDE_GFX_VERSION=12.0.1
      #
      # Enable debug logging during setup (remove for production):
      - OLLAMA_DEBUG=1
    # Uncomment if you get permission errors on /dev/kfd:
    # group_add:
    #   - video
    #   - render
```

### Key Differences from the Original Compose

1. **No `rocm` tag on the image name** — it's `ollama/ollama:rocm`, not
   `ollama/ollama:latest` with ROCm added
2. **Removed `HSA_OVERRIDE_GFX_VERSION=11.0.0`** — that was a guess.
   For gfx1201, if override is needed, it's `12.0.1`
3. **Device passthrough** uses `/dev/kfd` and `/dev/dri` which Docker
   Desktop's WSL2 backend passes through from the host

---

## Troubleshooting

### GPU Not Detected / Discovery Timeout

```
failure during GPU discovery error="failed to finish discovery before timeout"
```

**Cause:** HSA runtime can't initialize the gfx1201 agent in time.
Reported on ROCm 7.1.1 specifically.

**Fixes to try (in order):**

1. Use ROCm 6.4.1-based images (more stable for RDNA4 currently):
   ```bash
   # Check what ROCm version is in the image
   docker run --rm ollama/ollama:rocm cat /opt/rocm/.info/version
   ```

2. Set the GFX version override:
   ```yaml
   environment:
     - HSA_OVERRIDE_GFX_VERSION=12.0.1
   ```

3. Increase Ollama's discovery timeout:
   ```yaml
   environment:
     - OLLAMA_GPU_TIMEOUT=120
   ```

### TensileLibrary Errors

```
rocblaslt error: Cannot read .../hipblaslt/library/TensileLibrary_lazy_gfx1201.dat
```

**Cause:** Library exists but in wrong subdirectory in the container.

**Fix:** Use Option B (patched Dockerfile) above, or create the symlink
manually:

```bash
docker exec bifrost-docs-ollama bash -c '
  mkdir -p /usr/lib/ollama/rocm/hipblaslt/library &&
  for f in /usr/lib/ollama/rocm/rocblas/library/TensileLibrary*gfx1201*; do
    [ -f "$f" ] && ln -sf "$f" /usr/lib/ollama/rocm/hipblaslt/library/$(basename "$f");
  done
'
# Then restart:
docker restart bifrost-docs-ollama
```

### Permission Denied on /dev/kfd

```bash
# Check the group that owns /dev/kfd in WSL2:
ls -la /dev/kfd

# Add group_add to the compose service, or run:
docker exec bifrost-docs-ollama bash -c 'chmod 666 /dev/kfd'
```

### Verifying GPU Is Actually Being Used

```bash
# During inference, check GPU utilization in another terminal:
docker exec bifrost-docs-ollama bash -c '
  cat /sys/class/drm/card0/device/gpu_busy_percent 2>/dev/null || echo "N/A"
'

# Or watch Ollama's logs during a query:
docker logs -f bifrost-docs-ollama 2>&1 | grep -i "gpu\|rocm\|gfx"
```

---

## Performance Notes for RX 9070 (16GB VRAM)

| Model | Quant | VRAM Usage | Tokens/s (approx) |
|-------|-------|------------|-------------------|
| Llama 3.1 8B | Q4_K_M | ~5.5 GB | 40-60 t/s |
| Mistral 7B | Q4_K_M | ~4.8 GB | 45-65 t/s |
| Phi-3 Mini 3.8B | Q4_K_M | ~2.8 GB | 70-90 t/s |
| nomic-embed-text | native | ~0.3 GB | fast (embedding) |
| Llama 3.1 8B | Q8_0 | ~9.0 GB | 30-45 t/s |

> These are approximate — actual performance depends on driver version,
> ROCm build, and prompt length. RDNA4 ROCm optimization is still
> maturing, so expect improvements over the coming months.

With 16GB VRAM you can comfortably run an 8B chat model alongside the
embedding model simultaneously — important for the bifrost-docs workflow
where the bridge needs embeddings while you might be chatting.

---

## Validation Checklist

Run through this after initial setup:

```bash
# 1. GPU visible in container?
docker exec bifrost-docs-ollama bash -c 'ls /dev/kfd /dev/dri/render*'

# 2. ROCm detects the card?
docker exec bifrost-docs-ollama bash -c 'rocminfo 2>/dev/null | grep -A1 "Marketing Name"'

# 3. Ollama sees the GPU?
docker logs bifrost-docs-ollama 2>&1 | grep -i "rocm\|gfx\|gpu"

# 4. Embedding model works?
curl -s http://localhost:11434/api/embeddings \
  -d '{"model":"nomic-embed-text","prompt":"test embedding"}' | head -c 100

# 5. Chat model works?
curl -s http://localhost:11434/api/generate \
  -d '{"model":"llama3.1:8b","prompt":"What is 2+2?","stream":false}' \
  | python3 -m json.tool | head -5
```

If all 5 pass, the ROCm stack is working and ready for bifrost-docs.
