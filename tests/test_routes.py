"""Tests for Flask web routes and API endpoints."""

import io
import tempfile
import shutil
import pytest
from app import create_app
from app.config import Config


class TestConfig(Config):
    TESTING = True
    CHROMA_PERSIST_DIR = tempfile.mkdtemp()
    UPLOAD_FOLDER = tempfile.mkdtemp()
    GEMINI_API_KEY = "test_key_for_unit_tests"
    LLM_PROVIDERS = []
    GROQ_API_KEY = ""
    OPENROUTER_API_KEY = ""


@pytest.fixture(scope="module")
def app_client():
    test_config = TestConfig()
    app = create_app(test_config)
    with app.test_client() as client:
        yield client
    shutil.rmtree(test_config.CHROMA_PERSIST_DIR, ignore_errors=True)
    shutil.rmtree(test_config.UPLOAD_FOLDER, ignore_errors=True)


def test_index_route(app_client):
    response = app_client.get("/")
    assert response.status_code == 200
    assert b"DocChat" in response.data


def test_list_documents_empty(app_client):
    response = app_client.get("/api/documents")
    assert response.status_code == 200
    data = response.get_json()
    assert data["success"] is True
    assert isinstance(data["documents"], list)


def test_upload_text_file(app_client):
    file_content = b"Quantum computing uses qubits that can exist in superposition."
    data = {
        "file": (io.BytesIO(file_content), "quantum.txt")
    }
    response = app_client.post("/api/upload", data=data, content_type="multipart/form-data")
    assert response.status_code == 200
    result = response.get_json()
    assert result["success"] is True
    assert result["filename"] == "quantum.txt"
    assert "quantum.txt" in result["documents"]


def test_chat_empty_question(app_client):
    response = app_client.post("/api/chat", json={"question": ""})
    assert response.status_code == 400


def test_chat_clear_session(app_client):
    response = app_client.post("/api/chat/clear")
    assert response.status_code == 200
    assert response.get_json()["success"] is True


def test_delete_document_route(app_client):
    response = app_client.delete("/api/documents/quantum.txt")
    assert response.status_code == 200
    assert response.get_json()["success"] is True
    assert "quantum.txt" not in response.get_json()["documents"]


def test_chat_stream_empty_question(app_client):
    response = app_client.post("/api/chat/stream", json={"question": ""})
    assert response.status_code == 400


def test_chat_stream_no_documents(app_client):
    response = app_client.post("/api/chat/stream", json={"question": "What is Python?"})
    assert response.status_code == 200
    assert "text/event-stream" in response.content_type
    data = response.data.decode("utf-8")
    assert "data: " in data
    assert '"type": "done"' in data


# ---------------------------------------------------------------------------
# Failure-focused route tests
# ---------------------------------------------------------------------------

def test_upload_no_file_part(app_client):
    response = app_client.post("/api/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    result = response.get_json()
    assert result["success"] is False
    assert "No file part" in result["error"]


def test_upload_empty_filename(app_client):
    data = {"file": (io.BytesIO(b"hello"), "")}
    response = app_client.post("/api/upload", data=data, content_type="multipart/form-data")
    assert response.status_code == 400
    result = response.get_json()
    assert result["success"] is False
    assert "No file selected" in result["error"]


@pytest.mark.parametrize("filename", ["malware.exe", "image.png", "archive.zip"])
def test_upload_unsupported_file_extension(app_client, filename):
    data = {"file": (io.BytesIO(b"dummy content"), filename)}
    response = app_client.post("/api/upload", data=data, content_type="multipart/form-data")
    assert response.status_code == 400
    result = response.get_json()
    assert result["success"] is False
    assert "File type not supported" in result["error"]


@pytest.mark.parametrize("content", [b"", b"   \n\t  "])
def test_upload_empty_document(app_client, content):
    data = {"file": (io.BytesIO(content), "empty.txt")}
    response = app_client.post("/api/upload", data=data, content_type="multipart/form-data")
    assert response.status_code == 400
    result = response.get_json()
    assert result["success"] is False
    assert "empty" in result["error"].lower()


def test_upload_empty_reupload_preserves_existing_file(app_client):
    import os

    original = b"Original valid document content that must not be wiped."
    resp1 = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(original), "keep_me.txt")},
        content_type="multipart/form-data",
    )
    assert resp1.status_code == 200
    saved_path = os.path.join(app_client.application.config["UPLOAD_FOLDER"], "keep_me.txt")
    assert os.path.exists(saved_path)

    resp2 = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b""), "keep_me.txt")},
        content_type="multipart/form-data",
    )
    assert resp2.status_code == 400
    assert os.path.exists(saved_path)
    with open(saved_path, "rb") as f:
        assert f.read() == original

    app_client.delete("/api/documents/keep_me.txt")


def test_reupload_replaces_stale_chunks(app_client):
    resp1 = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"Old obsolete fact alpha."), "versioned.txt")},
        content_type="multipart/form-data",
    )
    assert resp1.status_code == 200

    resp2 = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"New updated fact beta."), "versioned.txt")},
        content_type="multipart/form-data",
    )
    assert resp2.status_code == 200
    details = [d for d in resp2.get_json()["documents_detailed"] if d["name"] == "versioned.txt"]
    assert len(details) == 1
    assert details[0]["chunks"] == 1

    app_client.delete("/api/documents/versioned.txt")


def test_chat_whitespace_only_question(app_client):
    response = app_client.post("/api/chat", json={"question": "   \n  "})
    assert response.status_code == 400
    assert response.get_json()["success"] is False


def test_chat_stream_whitespace_only_question(app_client):
    response = app_client.post("/api/chat/stream", json={"question": "   \t  "})
    assert response.status_code == 400
    assert response.get_json()["success"] is False


def test_chat_no_documents(app_client):
    response = app_client.post("/api/chat", json={"question": "What is the payload capacity?"})
    assert response.status_code == 200
    result = response.get_json()
    assert result["success"] is True
    assert result["sources"] == []
    assert "No documents have been uploaded yet" in result["answer"]


def test_delete_nonexistent_document(app_client):
    response = app_client.delete("/api/documents/does_not_exist.pdf")
    assert response.status_code == 200
    result = response.get_json()
    assert result["success"] is True
    assert "0 chunks deleted" in result["message"]


def test_chat_no_relevant_context(monkeypatch):
    chroma_dir = tempfile.mkdtemp()
    upload_dir = tempfile.mkdtemp()
    try:
        class LocalConfig(Config):
            TESTING = True
            CHROMA_PERSIST_DIR = chroma_dir
            UPLOAD_FOLDER = upload_dir
            GEMINI_API_KEY = "test_key"

        app = create_app(LocalConfig())
        with app.test_client() as client:
            client.post(
                "/api/upload",
                data={"file": (io.BytesIO(b"Mars has two moons named Phobos and Deimos."), "mars.txt")},
                content_type="multipart/form-data",
            )
            monkeypatch.setattr(app.retriever, "retrieve", lambda q, top_k=None: [])

            resp = client.post("/api/chat", json={"question": "What is the capital of France?"})
            assert resp.status_code == 200
            data = resp.get_json()
            assert data["success"] is True
            assert data["sources"] == []
            assert "No relevant document excerpts" in data["answer"]

            stream_resp = client.post("/api/chat/stream", json={"question": "What is the capital of France?"})
            assert stream_resp.status_code == 200
            body = b"".join(stream_resp.response).decode("utf-8")
            stream_resp.close()
            assert "No relevant document excerpts" in body
            assert '"type": "done"' in body
    finally:
        shutil.rmtree(chroma_dir, ignore_errors=True)
        shutil.rmtree(upload_dir, ignore_errors=True)


def test_chat_retrieval_failure_returns_500(monkeypatch):
    chroma_dir = tempfile.mkdtemp()
    upload_dir = tempfile.mkdtemp()
    try:
        class LocalConfig(Config):
            TESTING = True
            CHROMA_PERSIST_DIR = chroma_dir
            UPLOAD_FOLDER = upload_dir
            GEMINI_API_KEY = "test_key"

        app = create_app(LocalConfig())
        with app.test_client() as client:
            client.post(
                "/api/upload",
                data={"file": (io.BytesIO(b"Sample content for retrieval failure test."), "sample.txt")},
                content_type="multipart/form-data",
            )

            def fail_retrieve(q, top_k=None):
                raise RuntimeError("vector db unavailable")

            monkeypatch.setattr(app.retriever, "retrieve", fail_retrieve)

            resp = client.post("/api/chat", json={"question": "Tell me about sample"})
            assert resp.status_code == 500
            assert resp.get_json()["success"] is False

            stream_resp = client.post("/api/chat/stream", json={"question": "Tell me about sample"})
            assert stream_resp.status_code == 500
            assert "Document retrieval failed" in stream_resp.get_json()["error"]
    finally:
        shutil.rmtree(chroma_dir, ignore_errors=True)
        shutil.rmtree(upload_dir, ignore_errors=True)


def test_chat_with_missing_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)

    chroma_dir = tempfile.mkdtemp()
    upload_dir = tempfile.mkdtemp()
    try:
        class NoKeyConfig(Config):
            TESTING = True
            CHROMA_PERSIST_DIR = chroma_dir
            UPLOAD_FOLDER = upload_dir
            GEMINI_API_KEY = ""
            GEMINI_API_KEYS = []
            LLM_PROVIDERS = ["groq", "openrouter", "gemini"]
            GROQ_API_KEY = ""
            OPENROUTER_API_KEY = ""

        app = create_app(NoKeyConfig())
        with app.test_client() as client:
            client.post(
                "/api/upload",
                data={"file": (io.BytesIO(b"DocChat uses local embeddings with ChromaDB."), "info.txt")},
                content_type="multipart/form-data",
            )
            resp = client.post("/api/chat", json={"question": "What does DocChat use?"})
            assert resp.status_code == 502
            data = resp.get_json()
            assert data["success"] is False
            assert "No configured LLM provider" in data["error"]
            history = client.get("/api/chat/history").get_json()["history"]
            assert history == []
    finally:
        shutil.rmtree(chroma_dir, ignore_errors=True)
        shutil.rmtree(upload_dir, ignore_errors=True)

