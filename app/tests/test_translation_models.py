from pathlib import Path

from app.engine.languages import find_language
from app.engine.memory import TranslationMemory
from app.engine.translation_models import detect_prompt_format, resolve_prompt_format, translategemma_prompt
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.llm.base import LLMClient
from app.models.catalog import find_catalog_model
from app.settings import TranslationSettings
from app.tests.fakes import fake_translate
from app.tests.test_engine import make_epub


class FakeTranslateGemma(LLMClient):
    """Accetta solo il formato TranslateGemma: un messaggio utente, testo dopo due righe vuote."""

    context_size = 8192

    def __init__(self) -> None:
        self.calls = 0

    def chat(self, messages, params, cancel=None, on_token=None) -> str:
        assert len(messages) == 1 and messages[0]["role"] == "user"
        prompt = messages[0]["content"]
        assert prompt.startswith("You are a professional English (en) to Italian (it) translator.")
        assert "<seg" not in prompt
        self.calls += 1
        return fake_translate(prompt.split("\n\n\n", 1)[1]) + "<end_of_turn>"


def test_detect_prompt_format():
    assert detect_prompt_format("translategemma-12b-it.Q4_K_M.gguf") == "translategemma"
    assert detect_prompt_format("translategemma:4b") == "translategemma"  # nome Ollama
    assert detect_prompt_format("gemma-4-26B-A4B-it-UD-Q4_K_M.gguf") == "chat"
    assert detect_prompt_format("") == "chat"
    assert resolve_prompt_format("chat", "translategemma-4b-it.Q6_K.gguf") == "chat"  # scelta manuale
    assert find_catalog_model("translategemma-12b-it.Q4_K_M.gguf").key == "translategemma-12b"


def test_translategemma_prompt_official_layout():
    p = translategemma_prompt(find_language("ja"), find_language("zh"), "こんにちは")
    assert p.startswith("You are a professional Japanese (ja) to Chinese (zh-Hans) translator.")
    assert p.endswith("Please translate the following Japanese text into Chinese:\n\n\nこんにちは")


def test_job_with_translategemma(tmp_path: Path):
    client = FakeTranslateGemma()
    job = TranslationJob(EpubBook.open(make_epub(tmp_path / "b.epub", 5)), client,
                         TranslationSettings(review_pass=True, translate_title=True),
                         TranslationMemory(tmp_path / "tm.db"), "tg", 8192, prompt_format="translategemma")
    result = job.run(tmp_path / "out.epub")
    assert result.completed and not result.issues
    assert client.calls == job.total_segments + 1  # un segmento per richiesta (+ titolo), nessuna revisione


def test_builtin_uses_gemma_template_for_translategemma(tmp_path: Path):
    from app.llm.builtin import BuiltinLlamaClient

    model = tmp_path / "translategemma-4b-it.Q6_K.gguf"
    model.write_bytes(b"GGUF")
    cmd = BuiltinLlamaClient(str(model), prompt_format="translategemma").build_command(tmp_path / "llama-server")
    assert "--jinja" not in cmd and cmd[cmd.index("--chat-template") + 1] == "gemma"
    assert "--jinja" in BuiltinLlamaClient(str(model)).build_command(tmp_path / "llama-server")
