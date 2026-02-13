"""
bifrost-docs bridge service
Syncs documents from Paperless-ngx → Ollama embeddings → Qdrant vector DB.

Polls Paperless API for new/updated documents, chunks text, generates
embeddings via Ollama, and upserts vectors into Qdrant with metadata.
"""

import os
import sys
import time
import json
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional

import requests
import schedule
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    VectorParams,
    PointStruct,
    Filter,
    FieldCondition,
    MatchValue,
)

# ── Configuration ──────────────────────────────────────────
PAPERLESS_URL = os.environ.get("PAPERLESS_URL", "http://paperless:8000")
PAPERLESS_TOKEN = os.environ.get("PAPERLESS_API_TOKEN", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
QDRANT_URL = os.environ.get("QDRANT_URL", "http://qdrant:6333")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "60"))
CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE", "512"))
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "50"))

COLLECTION_NAME = "bifrost_documents"
EMBED_DIMENSION = 768  # nomic-embed-text default; adjust if using another model

# ── Logging ────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bridge")

# ── State tracking ─────────────────────────────────────────
# Sync state lives on the shared drive so both dev and prod
# instances see the same processing history.
STATE_DIR = os.environ.get("STATE_DIR", "/app/data")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "/app/output")
STATE_FILE = os.path.join(STATE_DIR, "last_sync.json")


def load_state() -> dict:
    """Load last sync state from disk."""
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"last_modified": None, "synced_hashes": {}}


def save_state(state: dict):
    """Persist sync state to disk."""
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# ── Paperless-ngx API ─────────────────────────────────────
def paperless_headers() -> dict:
    headers = {"Accept": "application/json"}
    if PAPERLESS_TOKEN:
        headers["Authorization"] = f"Token {PAPERLESS_TOKEN}"
    return headers


def fetch_documents(modified_after: Optional[str] = None) -> list[dict]:
    """Fetch documents from Paperless-ngx, optionally filtered by modified date."""
    docs = []
    url = f"{PAPERLESS_URL}/api/documents/"
    params = {"ordering": "modified", "page_size": 50}

    while url:
        try:
            resp = requests.get(url, headers=paperless_headers(), params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            for doc in data.get("results", []):
                # Skip if older than our last sync
                if modified_after and doc.get("modified", "") <= modified_after:
                    continue
                docs.append(doc)

            url = data.get("next")
            params = {}  # next URL already has params
        except requests.RequestException as e:
            log.error(f"Paperless API error: {e}")
            break

    return docs


def fetch_document_content(doc_id: int) -> str:
    """Download the full text content of a document."""
    try:
        url = f"{PAPERLESS_URL}/api/documents/{doc_id}/"
        resp = requests.get(url, headers=paperless_headers(), timeout=30)
        resp.raise_for_status()
        return resp.json().get("content", "")
    except requests.RequestException as e:
        log.error(f"Failed to fetch content for doc {doc_id}: {e}")
        return ""


# ── Text Chunking ──────────────────────────────────────────
def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """
    Split text into overlapping chunks by word count.
    Uses word boundaries for cleaner splits.
    """
    if not text or not text.strip():
        return []

    words = text.split()
    if len(words) <= chunk_size:
        return [text.strip()]

    chunks = []
    start = 0
    while start < len(words):
        end = start + chunk_size
        chunk = " ".join(words[start:end])
        if chunk.strip():
            chunks.append(chunk.strip())
        start = end - overlap

    return chunks


def content_hash(text: str) -> str:
    """Generate a hash of content to detect changes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ── Shared Output ──────────────────────────────────────────
def write_doc_output(doc: dict, chunks: list[str]):
    """
    Write a JSON sidecar to the shared output folder.
    Contains extracted metadata, chunk boundaries, and document info
    so the server instance (or any consumer) can pick it up.
    """
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    doc_id = doc["id"]

    output = {
        "doc_id": doc_id,
        "title": doc.get("title", ""),
        "correspondent": doc.get("correspondent"),
        "document_type": doc.get("document_type"),
        "tags": doc.get("tags", []),
        "created": doc.get("created", ""),
        "modified": doc.get("modified", ""),
        "added": doc.get("added", ""),
        "chunk_count": len(chunks),
        "chunks": chunks,
        "processed_at": datetime.now(timezone.utc).isoformat(),
        "embed_model": EMBED_MODEL,
        "chunk_config": {
            "size": CHUNK_SIZE,
            "overlap": CHUNK_OVERLAP,
        },
    }

    output_path = os.path.join(OUTPUT_DIR, f"doc_{doc_id}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    log.info(f"  Wrote output: {output_path}")


# ── Ollama Embeddings ──────────────────────────────────────
def get_embedding(text: str) -> Optional[list[float]]:
    """Get embedding vector from Ollama."""
    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/embeddings",
            json={"model": EMBED_MODEL, "prompt": text},
            timeout=120,
        )
        resp.raise_for_status()
        embedding = resp.json().get("embedding")
        return embedding
    except requests.RequestException as e:
        log.error(f"Ollama embedding error: {e}")
        return None


def ensure_model_available():
    """Pull the embedding model if not already available."""
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=10)
        resp.raise_for_status()
        models = [m["name"] for m in resp.json().get("models", [])]

        if not any(EMBED_MODEL in m for m in models):
            log.info(f"Pulling embedding model: {EMBED_MODEL}")
            resp = requests.post(
                f"{OLLAMA_URL}/api/pull",
                json={"name": EMBED_MODEL},
                timeout=600,
                stream=True,
            )
            resp.raise_for_status()
            for line in resp.iter_lines():
                if line:
                    status = json.loads(line).get("status", "")
                    if "success" in status.lower():
                        log.info(f"Model {EMBED_MODEL} pulled successfully")
                        break
        else:
            log.info(f"Embedding model {EMBED_MODEL} already available")
    except requests.RequestException as e:
        log.error(f"Failed to check/pull model: {e}")


# ── Qdrant Operations ─────────────────────────────────────
def init_qdrant(client: QdrantClient):
    """Create the collection if it doesn't exist."""
    collections = [c.name for c in client.get_collections().collections]
    if COLLECTION_NAME not in collections:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=EMBED_DIMENSION,
                distance=Distance.COSINE,
            ),
        )
        log.info(f"Created Qdrant collection: {COLLECTION_NAME}")
    else:
        log.info(f"Qdrant collection {COLLECTION_NAME} already exists")


def delete_doc_vectors(client: QdrantClient, doc_id: int):
    """Remove all vectors for a given Paperless document ID."""
    client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=Filter(
            must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))]
        ),
    )


def upsert_chunks(client: QdrantClient, doc: dict, chunks: list[str], embeddings: list[list[float]]):
    """Store chunk embeddings in Qdrant with document metadata."""
    points = []
    doc_id = doc["id"]

    for i, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
        # Deterministic point ID from doc_id + chunk index
        point_id_str = f"{doc_id}-{i}"
        point_id = int(hashlib.md5(point_id_str.encode()).hexdigest()[:15], 16)

        payload = {
            "doc_id": doc_id,
            "chunk_index": i,
            "total_chunks": len(chunks),
            "text": chunk,
            "title": doc.get("title", ""),
            "correspondent": doc.get("correspondent", None),
            "document_type": doc.get("document_type", None),
            "tags": doc.get("tags", []),
            "created": doc.get("created", ""),
            "modified": doc.get("modified", ""),
            "added": doc.get("added", ""),
        }

        points.append(PointStruct(id=point_id, vector=embedding, payload=payload))

    if points:
        client.upsert(collection_name=COLLECTION_NAME, points=points)
        log.info(f"  Upserted {len(points)} chunks for doc {doc_id}")


# ── Main Sync Loop ─────────────────────────────────────────
def sync_documents():
    """Main sync: fetch new docs, chunk, embed, store."""
    log.info("Starting sync cycle...")

    state = load_state()
    last_modified = state.get("last_modified")
    synced_hashes = state.get("synced_hashes", {})

    try:
        qdrant = QdrantClient(url=QDRANT_URL, timeout=30)
        init_qdrant(qdrant)
    except Exception as e:
        log.error(f"Qdrant connection failed: {e}")
        return

    docs = fetch_documents(modified_after=last_modified)

    if not docs:
        log.info("No new or updated documents found")
        return

    log.info(f"Found {len(docs)} documents to process")

    latest_modified = last_modified
    for doc in docs:
        doc_id = doc["id"]
        title = doc.get("title", f"doc-{doc_id}")

        # Fetch full content
        content = fetch_document_content(doc_id)
        if not content:
            log.warning(f"  Skipping doc {doc_id} ({title}): no content")
            continue

        # Check if content actually changed
        c_hash = content_hash(content)
        if synced_hashes.get(str(doc_id)) == c_hash:
            log.info(f"  Skipping doc {doc_id} ({title}): content unchanged")
            continue

        log.info(f"  Processing doc {doc_id}: {title}")

        # Chunk
        chunks = chunk_text(content)
        if not chunks:
            log.warning(f"  Skipping doc {doc_id}: no chunks generated")
            continue

        # Embed
        embeddings = []
        for chunk in chunks:
            emb = get_embedding(chunk)
            if emb is None:
                log.error(f"  Embedding failed for doc {doc_id}, aborting document")
                break
            embeddings.append(emb)

        if len(embeddings) != len(chunks):
            continue

        # Remove old vectors and insert new
        delete_doc_vectors(qdrant, doc_id)
        upsert_chunks(qdrant, doc, chunks, embeddings)

        # Write sidecar JSON to shared output (visible to server)
        write_doc_output(doc, chunks)

        # Track state
        synced_hashes[str(doc_id)] = c_hash
        if doc.get("modified") and (not latest_modified or doc["modified"] > latest_modified):
            latest_modified = doc["modified"]

    # Persist state
    state["last_modified"] = latest_modified
    state["synced_hashes"] = synced_hashes
    save_state(state)

    log.info("Sync cycle complete")


# ── Startup & Scheduling ──────────────────────────────────
def wait_for_services():
    """Block until Paperless, Ollama, and Qdrant are reachable."""
    services = {
        "Paperless": f"{PAPERLESS_URL}/api/",
        "Ollama": f"{OLLAMA_URL}/api/tags",
        "Qdrant": f"{QDRANT_URL}/collections",
    }

    for name, url in services.items():
        for attempt in range(30):
            try:
                headers = paperless_headers() if name == "Paperless" else {}
                resp = requests.get(url, headers=headers, timeout=5)
                if resp.status_code < 500:
                    log.info(f"  ✓ {name} is ready")
                    break
            except requests.ConnectionError:
                pass

            if attempt == 29:
                log.error(f"  ✗ {name} not reachable after 30 attempts, continuing anyway...")
            else:
                time.sleep(5)


def main():
    log.info("=" * 50)
    log.info("bifrost-docs bridge starting")
    log.info(f"  Paperless:  {PAPERLESS_URL}")
    log.info(f"  Ollama:     {OLLAMA_URL}")
    log.info(f"  Qdrant:     {QDRANT_URL}")
    log.info(f"  Model:      {EMBED_MODEL}")
    log.info(f"  Poll:       {POLL_INTERVAL}s")
    log.info(f"  Chunk:      {CHUNK_SIZE} words, {CHUNK_OVERLAP} overlap")
    log.info(f"  State:      {STATE_DIR}")
    log.info(f"  Output:     {OUTPUT_DIR}")
    log.info("=" * 50)

    log.info("Waiting for services...")
    wait_for_services()

    log.info("Ensuring embedding model is available...")
    ensure_model_available()

    # Run initial sync
    sync_documents()

    # Schedule recurring syncs
    schedule.every(POLL_INTERVAL).seconds.do(sync_documents)

    log.info(f"Polling every {POLL_INTERVAL}s — Ctrl+C to stop")
    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == "__main__":
    main()
