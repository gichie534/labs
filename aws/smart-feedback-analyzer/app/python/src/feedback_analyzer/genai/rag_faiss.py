"""Topic 6: Foundation Models — Bedrock Titan Embeddings v2 + FAISS Vector DB & RAG vs Fine-Tuning."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import boto3
import faiss
import numpy as np

from feedback_analyzer.config import LabConfig, repo_app_root
from feedback_analyzer.genai.bedrock_service import converse_text
from feedback_analyzer.genai.prompts import build_recommendation_prompt


def embed_text_bedrock(
    bedrock_client: Any,
    model_id: str,
    text: str,
    *,
    dimensions: int = 256,
) -> np.ndarray:
    """Call Amazon Titan Text Embeddings v2 and return an L2-normalized float32 vector."""
    body = json.dumps({"inputText": text, "dimensions": dimensions, "normalize": True})
    resp = bedrock_client.invoke_model(
        modelId=model_id,
        body=body,
        contentType="application/json",
        accept="application/json",
    )
    vec = np.asarray(json.loads(resp["body"].read())["embedding"], dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    return (vec / norm) if norm > 0 else vec


def build_faiss_index(vectors: np.ndarray) -> faiss.IndexFlatIP:
    """Build an exact cosine-similarity FAISS index (inner product over L2-normalized vectors)."""
    if vectors.ndim != 2 or vectors.shape[0] == 0:
        raise ValueError("vectors must be a non-empty 2D float32 array")
    mat = np.ascontiguousarray(vectors, dtype=np.float32)
    faiss.normalize_L2(mat)
    index = faiss.IndexFlatIP(mat.shape[1])
    index.add(mat)
    return index


def search_faiss_index(
    index: faiss.IndexFlatIP,
    query_vec: np.ndarray,
    metadata: list[dict[str, Any]],
    *,
    top_k: int = 3,
) -> list[dict[str, Any]]:
    q = np.ascontiguousarray(query_vec.reshape(1, -1), dtype=np.float32)
    faiss.normalize_L2(q)
    scores, indices = index.search(q, min(top_k, len(metadata)))
    hits: list[dict[str, Any]] = []
    for score, idx in zip(scores[0], indices[0], strict=True):
        if idx < 0:
            continue
        item = dict(metadata[int(idx)])
        item["similarity"] = round(float(score), 4)
        hits.append(item)
    return hits


def build_and_upload_faq_index(
    cfg: LabConfig,
    *,
    bedrock_client: Any | None = None,
    s3_client: Any | None = None,
) -> dict[str, Any]:
    """Embed `data/faqs.json` with Titan v2, build a FAISS index, and persist both to S3 `rag/`."""
    bedrock = bedrock_client or boto3.client("bedrock-runtime", region_name=cfg.region)
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)

    faqs_path: Path = repo_app_root() / "data" / "faqs.json"
    faqs: list[dict[str, Any]] = json.loads(faqs_path.read_text(encoding="utf-8"))

    vectors = np.vstack(
        [
            embed_text_bedrock(
                bedrock, cfg.bedrock_embed_model_id, f"{f['question']} {f['answer']}"
            )
            for f in faqs
        ]
    )
    index = build_faiss_index(vectors)

    with tempfile.TemporaryDirectory() as tmp:
        idx_file = Path(tmp) / "faqs.index"
        faiss.write_index(index, str(idx_file))
        idx_bytes = idx_file.read_bytes()

    if cfg.data_bucket:
        s3.put_object(Bucket=cfg.data_bucket, Key="rag/faqs.index", Body=idx_bytes)
        s3.put_object(
            Bucket=cfg.data_bucket,
            Key="rag/faqs_meta.json",
            Body=json.dumps(faqs, indent=2).encode("utf-8"),
            ContentType="application/json",
        )

    return {
        "faqs_indexed": len(faqs),
        "vector_dim": int(vectors.shape[1]),
        "index_s3_uri": f"s3://{cfg.data_bucket}/rag/faqs.index",
    }


def answer_faq_with_rag(
    cfg: LabConfig,
    question: str,
    *,
    top_k: int = 2,
    bedrock_client: Any | None = None,
    s3_client: Any | None = None,
) -> dict[str, Any]:
    """Load FAISS index from S3, retrieve top-k FAQ passages, and answer via Bedrock Converse."""
    bedrock = bedrock_client or boto3.client("bedrock-runtime", region_name=cfg.region)
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)

    idx_bytes = s3.get_object(Bucket=cfg.data_bucket, Key="rag/faqs.index")["Body"].read()
    faqs = json.loads(
        s3.get_object(Bucket=cfg.data_bucket, Key="rag/faqs_meta.json")["Body"].read().decode()
    )

    with tempfile.TemporaryDirectory() as tmp:
        idx_file = Path(tmp) / "faqs.index"
        idx_file.write_bytes(idx_bytes)
        index = faiss.read_index(str(idx_file))

    q_vec = embed_text_bedrock(bedrock, cfg.bedrock_embed_model_id, question)
    hits = search_faiss_index(index, q_vec, faqs, top_k=top_k)
    context = "\n".join(f"- [{h['category']}] Q: {h['question']} A: {h['answer']}" for h in hits)
    prompt = build_recommendation_prompt(question, context)
    answer = converse_text(bedrock, cfg.bedrock_model_id, prompt, max_tokens=250, temperature=0.1)

    return {"question": question, "retrieved": hits, "answer": answer}


def fine_tuning_vs_rag_matrix() -> list[dict[str, str]]:
    """Structured Topic 6 architectural comparison: Fine-Tuning vs FAISS RAG."""
    return [
        {
            "dimension": "Knowledge Freshness",
            "rag_faiss": "Instant — re-embed changed FAQs in seconds ($0.001) and overwrite S3 index.",
            "fine_tuning": "Slow — requires curating JSONL pairs and re-running Bedrock/SageMaker fine-tuning.",
        },
        {
            "dimension": "Hallucination & Attribution",
            "rag_faiss": "High grounding — cites exact FAQ policy IDs ($15 credit, 30-day window).",
            "fine_tuning": "Teaches tone/format well, but still prone to hallucinating updated policy numbers.",
        },
        {
            "dimension": "Cost Profile (Lab / Prod)",
            "rag_faiss": "Pay-per-token Converse + Titan Embeddings + S3 FAISS (~$0 idle).",
            "fine_tuning": "Training job cost + Provisioned Throughput hourly commitment on Bedrock.",
        },
        {
            "dimension": "Best Fit for Sentilytics",
            "rag_faiss": "Dynamic FAQ & weekly complaint policy Q&A (chosen default).",
            "fine_tuning": "Consistent brand-voice email styling or narrow high-volume domain classification.",
        },
    ]
