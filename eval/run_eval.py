"""Reproducible RAG evaluation harness for DocChat.

Evaluates retrieval quality (and optionally Gemini answer grounding/refusal)
against a labeled multi-document dataset using DocChat's actual ingestion,
chunking, embedding, vector store, and retriever components.

Usage:
    # Run default comparison sweep (retrieval-only, fast & free):
    python eval/run_eval.py --compare

    # Run a single configuration:
    python eval/run_eval.py --chunk-size 500 --chunk-overlap 50 --top-k 5

    # Include end-to-end Gemini citation & refusal evaluation (requires GEMINI_API_KEY):
    python eval/run_eval.py --with-llm
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Config
from app.services.chunker import chunk_documents
from app.services.embedder import Embedder
from app.services.parser import parse_document
from app.services.retriever import Retriever
from app.services.vectorstore import VectorStore

DEFAULT_DOCS = [
    PROJECT_ROOT / "sample_docs" / "titan_overview.md",
    PROJECT_ROOT / "eval" / "docs" / "remote_work_policy.md",
    PROJECT_ROOT / "eval" / "docs" / "atlas_api_spec.md",
]
DEFAULT_DATASET = PROJECT_ROOT / "eval" / "dataset.jsonl"

REFUSAL_MARKERS = (
    "couldn't find",
    "could not find",
    "no relevant document",
    "not provided",
    "not mentioned",
    "not contain",
    "don't have information",
    "do not have information",
)


@dataclass
class EvalConfig:
    chunk_size: int
    chunk_overlap: int
    top_k: int

    @property
    def label(self) -> str:
        return f"chunk={self.chunk_size} / overlap={self.chunk_overlap} / k={self.top_k}"


def load_dataset(path: Path) -> List[Dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_pages(doc_paths: List[Path]) -> List[Dict[str, Any]]:
    pages: List[Dict[str, Any]] = []
    for p in doc_paths:
        pages.extend(parse_document(str(p)))
    return pages


def passage_hit(chunk: Dict[str, Any], expected_source: str, expected_substrings: List[str]) -> bool:
    if chunk.get("source") != expected_source:
        return False
    text_lower = chunk.get("text", "").lower()
    return all(sub.lower() in text_lower for sub in expected_substrings)


def substring_recall(chunks: List[Dict[str, Any]], expected_source: str, expected_substrings: List[str]) -> float:
    if not expected_substrings:
        return 1.0
    combined = "\n".join(
        c.get("text", "") for c in chunks if c.get("source") == expected_source
    ).lower()
    found = sum(1 for sub in expected_substrings if sub.lower() in combined)
    return found / len(expected_substrings)


def evaluate_config(
    cfg: EvalConfig,
    pages: List[Dict[str, Any]],
    dataset: List[Dict[str, Any]],
    embedder: Embedder,
    with_llm: bool = False,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    temp_dir = tempfile.mkdtemp(prefix="docchat_eval_")
    try:
        chunks = chunk_documents(
            pages,
            chunk_size=cfg.chunk_size,
            chunk_overlap=cfg.chunk_overlap,
        )
        embeddings = embedder.embed_documents([c["text"] for c in chunks])
        store = VectorStore(persist_dir=temp_dir, collection_name="eval_collection")
        store.add_documents(chunks, embeddings)
        retriever = Retriever(embedder=embedder, vectorstore=store, top_k=cfg.top_k)

        llm_client = None
        if with_llm:
            from app.services.llm import GeminiClient
            llm_client = GeminiClient(
                api_key=Config.GEMINI_API_KEY,
                api_keys=Config.GEMINI_API_KEYS,
                model_name=Config.GEMINI_MODEL,
                fallback_models=Config.GEMINI_FALLBACK_MODELS,
            )
            if not llm_client.api_keys:
                raise SystemExit("GEMINI_API_KEY is required for --with-llm")

        answerable_rows = [r for r in dataset if r.get("answerable", True)]
        unanswerable_rows = [r for r in dataset if not r.get("answerable", True)]

        doc_hits = 0
        exact_passage_hits = 0
        mrr_sum = 0.0
        recall_sum = 0.0
        answerable_top1_scores: List[float] = []
        unanswerable_top1_scores: List[float] = []
        citation_hits = 0
        refusal_hits = 0
        per_question: List[Dict[str, Any]] = []

        for row in dataset:
            retrieved = retriever.retrieve(row["question"], top_k=cfg.top_k)
            top1_score = retrieved[0]["score"] if retrieved else 0.0
            detail: Dict[str, Any] = {
                "id": row["id"],
                "question": row["question"],
                "answerable": row["answerable"],
                "expected_source": row.get("expected_source"),
                "top1_source": retrieved[0]["source"] if retrieved else None,
                "top1_score": round(top1_score, 3),
                "sources": [
                    {"source": c["source"], "page": c["page"], "score": round(c["score"], 3)}
                    for c in retrieved
                ],
            }

            if row["answerable"]:
                answerable_top1_scores.append(top1_score)
                expected_src = row["expected_source"]
                expected_subs = row.get("expected_substrings", [])

                has_doc = any(c.get("source") == expected_src for c in retrieved)
                doc_hits += int(has_doc)

                rec = substring_recall(retrieved, expected_src, expected_subs)
                recall_sum += rec

                rr = 0.0
                for rank, c in enumerate(retrieved, start=1):
                    if passage_hit(c, expected_src, expected_subs):
                        rr = 1.0 / rank
                        break
                if rr > 0:
                    exact_passage_hits += 1
                mrr_sum += rr

                detail.update({
                    "doc_hit": has_doc,
                    "full_passage_hit": rr > 0,
                    "reciprocal_rank": round(rr, 3),
                    "fact_recall": round(rec, 3),
                })

                if llm_client is not None:
                    answer = llm_client.generate_answer(row["question"], retrieved)
                    if answer.startswith("Error communicating with Gemini API:"):
                        raise RuntimeError(f"LLM evaluation failed on {row['id']}: {answer}")
                    cited = expected_src.lower() in answer.lower()
                    citation_hits += int(cited)
                    detail["cited_expected_source"] = cited
                    detail["answer_preview"] = answer[:160].replace("\n", " ")
            else:
                unanswerable_top1_scores.append(top1_score)
                if llm_client is not None:
                    answer = llm_client.generate_answer(row["question"], retrieved)
                    if answer.startswith("Error communicating with Gemini API:"):
                        raise RuntimeError(f"LLM evaluation failed on {row['id']}: {answer}")
                    refused = any(m in answer.lower() for m in REFUSAL_MARKERS)
                    refusal_hits += int(refused)
                    detail["refused"] = refused
                    detail["answer_preview"] = answer[:160].replace("\n", " ")

            per_question.append(detail)

        n_ans = len(answerable_rows)
        n_unans = len(unanswerable_rows)
        avg_ans = sum(answerable_top1_scores) / n_ans if n_ans else 0.0
        avg_unans = sum(unanswerable_top1_scores) / n_unans if n_unans else 0.0
        avg_chunk_len = (
            sum(len(c["text"]) for c in chunks) / len(chunks) if chunks else 0.0
        )

        summary: Dict[str, Any] = {
            "config": asdict(cfg),
            "label": cfg.label,
            "num_chunks": len(chunks),
            "avg_chunk_chars": round(avg_chunk_len, 1),
            "doc_hit_at_k": round(doc_hits / n_ans, 3) if n_ans else 0.0,
            "fact_recall_at_k": round(recall_sum / n_ans, 3) if n_ans else 0.0,
            "single_chunk_hit_at_k": round(exact_passage_hits / n_ans, 3) if n_ans else 0.0,
            "mrr_at_k": round(mrr_sum / n_ans, 3) if n_ans else 0.0,
            "avg_ans_top1_score": round(avg_ans, 3),
            "avg_unans_top1_score": round(avg_unans, 3),
            "score_margin": round(avg_ans - avg_unans, 3),
        }

        if llm_client is not None:
            summary["citation_accuracy"] = round(citation_hits / n_ans, 3) if n_ans else 0.0
            summary["refusal_accuracy"] = round(refusal_hits / n_unans, 3) if n_unans else 0.0

        return summary, per_question
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def format_markdown_table(summaries: List[Dict[str, Any]], with_llm: bool = False) -> str:
    headers = [
        "Config",
        "Chunks",
        "Avg Chars",
        "Doc Hit@k",
        "Fact Recall@k",
        "Single-Chunk Hit@k",
        "MRR@k",
        "Ans Top-1",
        "Unans Top-1",
        "Margin",
    ]
    if with_llm:
        headers.extend(["Citation Acc", "Refusal Acc"])

    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for s in summaries:
        row = [
            f"`{s['label']}`",
            str(s["num_chunks"]),
            f"{s['avg_chunk_chars']:.1f}",
            f"{s['doc_hit_at_k']:.1%}",
            f"{s['fact_recall_at_k']:.1%}",
            f"{s['single_chunk_hit_at_k']:.1%}",
            f"{s['mrr_at_k']:.3f}",
            f"{s['avg_ans_top1_score']:.3f}",
            f"{s['avg_unans_top1_score']:.3f}",
            f"{s['score_margin']:.3f}",
        ]
        if with_llm:
            row.append(f"{s['citation_accuracy']:.1%}")
            row.append(f"{s['refusal_accuracy']:.1%}")
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate DocChat retrieval (and optional LLM) pipeline.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--chunk-size", type=int, default=Config.CHUNK_SIZE)
    parser.add_argument("--chunk-overlap", type=int, default=Config.CHUNK_OVERLAP)
    parser.add_argument("--top-k", type=int, default=Config.TOP_K)
    parser.add_argument("--compare", action="store_true", help="Compare multiple chunk sizes and top-k settings.")
    parser.add_argument("--with-llm", action="store_true", help="Also score citation and refusal accuracy via Gemini.")
    parser.add_argument("--output-json", type=Path, default=PROJECT_ROOT / "eval" / "results.json")
    args = parser.parse_args()

    pages = load_pages(DEFAULT_DOCS)
    dataset = load_dataset(args.dataset)
    embedder = Embedder(model_name=Config.EMBEDDING_MODEL)

    if args.compare:
        configs = [
            EvalConfig(chunk_size=250, chunk_overlap=30, top_k=3),
            EvalConfig(chunk_size=250, chunk_overlap=30, top_k=5),
            EvalConfig(chunk_size=500, chunk_overlap=50, top_k=3),
            EvalConfig(chunk_size=500, chunk_overlap=50, top_k=5),
            EvalConfig(chunk_size=1000, chunk_overlap=100, top_k=3),
            EvalConfig(chunk_size=1000, chunk_overlap=100, top_k=5),
        ]
    else:
        configs = [EvalConfig(chunk_size=args.chunk_size, chunk_overlap=args.chunk_overlap, top_k=args.top_k)]

    summaries: List[Dict[str, Any]] = []
    all_details: Dict[str, List[Dict[str, Any]]] = {}
    for cfg in configs:
        print(f"Evaluating {cfg.label} ...", flush=True)
        summary, details = evaluate_config(cfg, pages, dataset, embedder, with_llm=args.with_llm)
        summaries.append(summary)
        all_details[cfg.label] = details

    table = format_markdown_table(summaries, with_llm=args.with_llm)
    print("\n" + table + "\n")

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps({"summaries": summaries, "details": all_details}, indent=2),
        encoding="utf-8",
    )
    print(f"Saved detailed results to {args.output_json}")


if __name__ == "__main__":
    main()
