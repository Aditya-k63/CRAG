"""Repo-specific eval steps for CRAG.

Touches the real system: database schema, fixture knowledge base seeding and
one invocation of the LangGraph CRAG agent. The runner stays generic.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
KB_PATH = Path(__file__).resolve().parent / "fixtures" / "kb.json"

_agent = None


def get_agent():
    """Import the CRAG graph once, after .env is loaded and the schema exists."""
    global _agent
    if _agent is None:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
        from db import init_db_schema
        from rag_query import crag_agent

        init_db_schema()
        _agent = crag_agent
    return _agent


def load_kb() -> list[dict]:
    return json.loads(KB_PATH.read_text(encoding="utf-8"))


def seed_kb(force: bool = False) -> int:
    """Insert the fixture KB chunks that are not in the database yet."""
    from config import get_embedder
    from db import get_connection, release_connection

    embedder = get_embedder()
    conn = get_connection()
    inserted = 0
    try:
        with conn.cursor() as cur:
            for document in load_kb():
                source = document["source"]
                if force:
                    cur.execute(
                        "DELETE FROM document_sections WHERE meta->>'source' = %s",
                        (source,),
                    )
                for index, content in enumerate(document["chunks"]):
                    cur.execute(
                        """
                        SELECT 1 FROM document_sections
                        WHERE meta->>'source' = %s AND (meta->>'chunk_index')::int = %s
                        LIMIT 1
                        """,
                        (source, index),
                    )
                    if cur.fetchone():
                        continue
                    embedding = embedder.encode(content).tolist()
                    cur.execute(
                        "INSERT INTO document_sections (content, meta, embedding) VALUES (%s, %s, %s)",
                        (
                            content,
                            json.dumps({"source": source, "chunk_index": index}),
                            embedding,
                        ),
                    )
                    inserted += 1
        conn.commit()
    finally:
        release_connection(conn)
    return inserted


def run_question(question: str, top_k: int = 3) -> dict:
    """Invoke the CRAG graph and normalize its output for the runner."""
    agent = get_agent()
    state = {
        "query": question,
        "retrieved_chunks": [],
        "evaluation": "",
        "final_answer": "",
        "top_k": top_k,
        "sources": [],
    }
    output = agent.invoke(state)
    chunks = output.get("retrieved_chunks") or []
    contexts = [chunk[0] for chunk in chunks]
    sources = [chunk[2] if len(chunk) > 2 else "unknown" for chunk in chunks]
    return {
        "question": question,
        "answer": output.get("final_answer", ""),
        "contexts": contexts,
        "sources": sources,
        "crag_grade": output.get("evaluation"),
    }
