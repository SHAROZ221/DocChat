# DocChat

**Ask questions about your documents and inspect the passages behind each answer.** DocChat is a Flask application that indexes uploaded files locally, retrieves relevant text with semantic search, and uses Google Gemini to generate answers with source references.

## Why this project

DocChat demonstrates a complete retrieval-augmented generation (RAG) workflow: document ingestion, metadata-preserving chunking, local embeddings, persistent vector search, and grounded answer generation. The interface supports follow-up questions and shows source excerpts with page or section information so users can review the retrieved context.

## Features

- Upload PDF, DOCX, PPTX, XLSX, TXT, and Markdown files (up to 50 MB per file).
- Extract text while retaining page, slide, or worksheet metadata where available.
- Split content into overlapping chunks and create embeddings locally with Sentence Transformers.
- Store and search embeddings in a persistent ChromaDB collection using cosine distance.
- Ask questions through a Gemini model; view retrieved source excerpts and relevance scores.
- Manage indexed documents, clear the conversation, and use the responsive light/dark interface.

## Architecture

```text
Upload → Parse → Chunk with metadata → Local embeddings → ChromaDB
                                                        ↓
Question → Embed → Retrieve top-k chunks → Gemini → Answer + source excerpts
```

The application sends the question and retrieved context to the configured Gemini API. Document parsing, embedding, and vector storage run in the app. Answers can still be incomplete or incorrect, so use the displayed source excerpts to verify them.

## Run locally

### Requirements

- Python 3.10 or newer
- A Gemini API key for answer generation ([Google AI Studio](https://aistudio.google.com/apikey))

### Setup

```bash
git clone https://github.com/SHAROZ221/DocChat.git
cd DocChat
python -m venv .venv
```

Activate the environment:

```bash
# Windows PowerShell
.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

Install dependencies and configure the key:

```bash
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env`, then set `GEMINI_API_KEY` in `.env`. On PowerShell:

```powershell
Copy-Item .env.example .env
```

Start the server:

```bash
python run.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). The first document upload may take longer because Sentence Transformers downloads its embedding model if it is not cached locally.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | empty | API key used for Gemini answer generation |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary Gemini model name |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.7-flash,gemini-3.6-flash,gemini-2.5-flash` | Comma-separated fallback models |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | Sentence Transformers model used for local embeddings |
| `CHROMA_PERSIST_DIR` | `chroma_db` | Persistent vector database directory |
| `UPLOAD_FOLDER` | `app/uploads` | Uploaded file storage directory |
| `CHUNK_SIZE` | `500` | Target chunk size in characters |
| `CHUNK_OVERLAP` | `50` | Chunk overlap in characters |
| `TOP_K` | `5` | Number of chunks retrieved per question |

`GEMINI_API_KEYS` is also supported as a comma-separated list of keys. Keep credentials in `.env`; do not commit that file.

## API overview

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/` | Web interface |
| `POST` | `/api/upload` | Upload and index a document |
| `GET` | `/api/documents` | List indexed documents |
| `DELETE` | `/api/documents/<source>` | Remove a document from the index |
| `POST` | `/api/chat/stream` | Ask a question and stream the response |
| `POST` | `/api/chat/clear` | Clear the current conversation |

## Project layout

```text
app/
  routes/       Flask endpoints for the UI, uploads, and chat
  services/     Parsing, chunking, embeddings, retrieval, storage, and Gemini client
  static/       CSS and browser-side JavaScript
  templates/    Jinja templates
tests/          Unit and route tests
sample_docs/    Example document for trying the app
run.py          Local application entry point
```

## Evaluation & Design Decisions

DocChat includes a reproducible RAG evaluation harness in [eval/run_eval.py](eval/run_eval.py) backed by a labeled 18-question dataset across 3 documents (`eval/dataset.jsonl`, including 4 unanswerable queries).

```bash
python eval/run_eval.py --compare
```

On `all-MiniLM-L6-v2`, **`chunk=500 / overlap=50`** hit **100.0% Fact Recall@k** and **100.0% Single-Chunk Hit@k** with the widest separation margin (**0.141**) between answerable (`0.607`) and unanswerable (`0.466`) top-1 scores — outperforming both `chunk=250` (fragmented: `64.3%` Single-Chunk Hit@k) and `chunk=1000` (diluted margin: `0.100`). See [eval/EVALUATION.md](eval/EVALUATION.md) for the full comparison table and trade-off analysis.

## Try it

Upload `sample_docs/titan_overview.md`, then ask a question such as “What is the payload capacity?” Check the source excerpt and metadata beneath the answer. Follow up with a question that depends on the previous turn, then ask about a detail that is absent from the document to see how the app handles missing context.

## Skills shown

Python, Flask, document processing, sentence-transformer embeddings, ChromaDB, retrieval-augmented generation, Gemini API integration, streaming responses, and automated tests.

## Author

**Sharoz** · BCA student · GenAI / LLM application engineering

[GitHub](https://github.com/SHAROZ221) · [LinkedIn](https://www.linkedin.com/in/sharoz-mohd-86057a408/)

Licensed under the MIT License. See [LICENSE](LICENSE).
