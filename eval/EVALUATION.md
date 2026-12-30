# RAG Evaluation & Chunking Design Decision

This document records the results of DocChat's reproducible evaluation harness ([`run_eval.py`](run_eval.py)) and explains why DocChat defaults to **`CHUNK_SIZE=500`, `CHUNK_OVERLAP=50`, `TOP_K=5`**.

## Evaluation Dataset

- **Corpus (3 documents):**
  - [`../sample_docs/titan_overview.md`](../sample_docs/titan_overview.md) (technical system overview)
  - [`docs/remote_work_policy.md`](docs/remote_work_policy.md) (internal HR/security policy)
  - [`docs/atlas_api_spec.md`](docs/atlas_api_spec.md) (API specification)
- **Dataset ([`dataset.jsonl`](dataset.jsonl)):** **18 questions** total
  - **14 answerable** questions with expected source filename, required factual substrings, and reference answers
  - **4 unanswerable** questions (`q15`–`q18`) covering missing facts from each doc plus a completely off-topic question
- **Metrics:**
  - **Doc Hit@k:** % of answerable questions where the expected document appears in the top-`k` chunks
  - **Fact Recall@k:** average % of required supporting substrings found across retrieved chunks from the expected document
  - **Single-Chunk Hit@k:** % of answerable questions where *all* required supporting facts appear together in a single retrieved chunk
  - **MRR@k:** Mean Reciprocal Rank of the first chunk containing the full supporting passage
  - **Ans Top-1 / Unans Top-1 / Margin:** mean cosine similarity of the `#1` chunk for answerable vs. unanswerable queries (`Margin = Ans Top-1 - Unans Top-1`)

## Reproducing the Run

```bash
# Retrieval-only comparison sweep (local, no API calls)
python eval/run_eval.py --compare

# Optional: include Gemini citation & refusal accuracy (requires GEMINI_API_KEY)
python eval/run_eval.py --with-llm
```

Detailed per-question outputs are saved to [`results.json`](results.json).

## Comparison Results

Embedding model: `all-MiniLM-L6-v2` (cosine similarity via ChromaDB).

| Config | Chunks | Avg Chars | Doc Hit@k | Fact Recall@k | Single-Chunk Hit@k | MRR@k | Ans Top-1 | Unans Top-1 | Margin |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `chunk=250 / overlap=30 / k=3` | 33 | 171.6 | 100.0% | 92.9% | 64.3% | 0.429 | 0.582 | 0.478 | 0.104 |
| `chunk=250 / overlap=30 / k=5` | 33 | 171.6 | 100.0% | 95.2% | 64.3% | 0.429 | 0.582 | 0.478 | 0.104 |
| `chunk=500 / overlap=50 / k=3` | 17 | 322.6 | 100.0% | 100.0% | 100.0% | 0.881 | 0.607 | 0.466 | 0.141 |
| `chunk=500 / overlap=50 / k=5` | 17 | 322.6 | 100.0% | 100.0% | 100.0% | 0.881 | 0.607 | 0.466 | 0.141 |
| `chunk=1000 / overlap=100 / k=3` | 10 | 549.7 | 100.0% | 100.0% | 100.0% | 0.952 | 0.578 | 0.478 | 0.100 |
| `chunk=1000 / overlap=100 / k=5` | 10 | 549.7 | 100.0% | 100.0% | 100.0% | 0.952 | 0.578 | 0.478 | 0.100 |

## Design Decision: Why `chunk_size=500` with `chunk_overlap=50`?

1. **`chunk=250` is too small (context fragmentation):**
   Splitting into 33 small chunks (`avg 171.6 chars`) breaks multi-fact sections across chunk boundaries. `Single-Chunk Hit@k` drops from **100.0% → 64.3%**, and `MRR@k` drops from **0.881 → 0.429**. Even raising `k` from 3 to 5 leaves `Fact Recall@k` at `95.2%` instead of `100.0%`.
2. **`chunk=1000` inflates MRR via coarse chunks but dilutes embeddings:**
   With only 10 large chunks (`avg 549.7 chars`), entire sections land in one chunk, pushing `MRR@k` to `0.952`. However, embedding dilution lowers the average answerable top-1 score (`0.607 → 0.578`) and raises the unanswerable top-1 score (`0.466 → 0.478`), shrinking the separation **Margin from `0.141` to `0.100`**. Larger chunks also send more unrelated text to the LLM per query.
3. **`chunk=500` is the best precision/recall balance:**
   It hits **100.0% Doc Hit@k**, **100.0% Fact Recall@k**, and **100.0% Single-Chunk Hit@k**, while achieving the **widest score margin (`0.141`)** between answerable and unanswerable questions. That makes similarity scores more trustworthy in the UI and sets a cleaner foundation for any future low-confidence warning threshold.
4. **Why keep `TOP_K=5` as default?**
   On this 3-document benchmark, `k=3` and `k=5` tie for `chunk=500` because every answer appears in the top 3. Keeping `TOP_K=5` gives extra headroom on larger, real-world uploads where multiple sections contribute partial answers, while still keeping prompt size modest.

## Limitations & Next Steps

- This is a small, clean synthetic corpus (3 Markdown files, 18 questions); real PDFs/DOCX files with noisy formatting or tables will show lower baseline scores.
- Retrieval-only metrics do not guarantee faithful LLM synthesis. Run `python eval/run_eval.py --with-llm` with a configured `GEMINI_API_KEY` to measure citation and refusal accuracy end-to-end.
- Notice that unanswerable questions still score ~`0.466` with `all-MiniLM-L6-v2`; adding a low-confidence UI banner (or hybrid BM25 + reranking) is a natural next improvement.
