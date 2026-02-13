"""
title: Document Search (Qdrant RAG)
description: Search your household documents indexed in Qdrant via the bifrost-docs pipeline.
author: bifrost-docs
version: 0.1.0
"""

import json
import requests
from typing import Any, Callable


class Tools:
    def __init__(self):
        self.qdrant_url = "http://qdrant:6333"
        self.ollama_url = "http://host.docker.internal:11434"
        self.collection = "bifrost_documents"
        self.embed_model = "nomic-embed-text"
        self.top_k = 5

    def _get_embedding(self, text: str) -> list[float]:
        """Get embedding vector from Ollama."""
        resp = requests.post(
            f"{self.ollama_url}/api/embeddings",
            json={"model": self.embed_model, "prompt": text},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["embedding"]

    def search_documents(
        self,
        query: str,
        __event_emitter__: Callable[[dict], Any] = None,
    ) -> str:
        """
        Search your household documents for information relevant to the query.
        Use this when the user asks about bills, receipts, contracts, letters,
        resumes, or any document that has been uploaded to the system.

        :param query: The search query describing what to find in documents.
        :return: Relevant document excerpts with source information.
        """
        if __event_emitter__:
            __event_emitter__(
                {"type": "status", "data": {"description": "Searching documents...", "done": False}}
            )

        try:
            # Generate query embedding
            embedding = self._get_embedding(query)

            # Search Qdrant
            resp = requests.post(
                f"{self.qdrant_url}/collections/{self.collection}/points/search",
                json={
                    "vector": embedding,
                    "limit": self.top_k,
                    "with_payload": True,
                    "score_threshold": 0.3,
                },
                timeout=15,
            )
            resp.raise_for_status()
            results = resp.json().get("result", [])

            if not results:
                if __event_emitter__:
                    __event_emitter__(
                        {"type": "status", "data": {"description": "No matching documents found.", "done": True}}
                    )
                return "No matching documents found for this query."

            # Format results
            output_parts = []
            seen_docs = set()

            for hit in results:
                payload = hit.get("payload", {})
                score = hit.get("score", 0)
                doc_id = payload.get("document_id", "?")
                title = payload.get("title", "Untitled")
                text = payload.get("text", "")
                chunk_idx = payload.get("chunk_index", 0)
                total_chunks = payload.get("total_chunks", 1)
                doc_type = payload.get("document_type", "")
                correspondent = payload.get("correspondent", "")
                created = payload.get("created", "")

                # Build source info
                source_parts = [f"Document: {title}"]
                if correspondent:
                    source_parts.append(f"From: {correspondent}")
                if doc_type:
                    source_parts.append(f"Type: {doc_type}")
                if created:
                    source_parts.append(f"Date: {created[:10]}")
                source_parts.append(f"Relevance: {score:.0%}")
                source_parts.append(f"Chunk {chunk_idx + 1}/{total_chunks}")

                source_info = " | ".join(source_parts)
                output_parts.append(f"--- {source_info} ---\n{text}\n")
                seen_docs.add(doc_id)

            header = f"Found {len(results)} relevant excerpts from {len(seen_docs)} document(s):\n\n"

            if __event_emitter__:
                __event_emitter__(
                    {
                        "type": "status",
                        "data": {
                            "description": f"Found {len(results)} results from {len(seen_docs)} document(s).",
                            "done": True,
                        },
                    }
                )

            return header + "\n".join(output_parts)

        except requests.exceptions.ConnectionError:
            error_msg = "Could not connect to document search service (Qdrant). Is it running?"
            if __event_emitter__:
                __event_emitter__(
                    {"type": "status", "data": {"description": error_msg, "done": True}}
                )
            return error_msg
        except Exception as e:
            error_msg = f"Document search error: {str(e)}"
            if __event_emitter__:
                __event_emitter__(
                    {"type": "status", "data": {"description": error_msg, "done": True}}
                )
            return error_msg
