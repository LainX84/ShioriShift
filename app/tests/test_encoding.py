"""Regressione: i server (llama-server, LM Studio) inviano UTF-8 senza charset nell'header."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

from app.llm.base import GenParams
from app.llm.remote import OllamaClient, OpenAICompatClient

TEXT = "“Ho sempre amato la parola magia,” disse. È così: perché no? «Già» — l’altro"


def _server(kind: str) -> str:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # noqa: ANN002
            pass

        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            if kind == "sse":
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                raw = TEXT.encode("utf-8")
                # spezza volutamente i caratteri multibyte tra un pacchetto e l'altro
                for i in range(0, len(TEXT), 3):
                    chunk = {"choices": [{"delta": {"content": TEXT[i : i + 3]}}]}
                    self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                assert raw
            else:
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for i in range(0, len(TEXT), 3):
                    line = {"message": {"content": TEXT[i : i + 3]}, "done": False}
                    self.wfile.write((json.dumps(line, ensure_ascii=False) + "\n").encode())
                self.wfile.write(b'{"done": true}\n')

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def test_openai_stream_utf8():
    client = OpenAICompatClient(_server("sse") + "/v1", "m")
    assert client.chat([{"role": "user", "content": "x"}], GenParams()) == TEXT


def test_ollama_stream_utf8():
    client = OllamaClient(_server("ndjson"), "m", 8192)
    assert client.chat([{"role": "user", "content": "x"}], GenParams()) == TEXT
