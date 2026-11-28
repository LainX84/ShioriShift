from pathlib import Path

from app.llm.base import LLMClient
from app.models.benchmark import BENCH_TEXT, BenchmarkStore, benchmark_messages, run_benchmark


class StreamingFake(LLMClient):
    def chat(self, messages, params, cancel=None, on_token=None) -> str:
        words = ["parola"] * 40
        for w in words:
            on_token(w)
        return " ".join(words)


class TimedFake(StreamingFake):
    def timed_chat(self, messages, params):
        assert params.temperature == 0.0
        return {"predicted_per_second": 31.5, "prompt_per_second": 820.0}


def test_store_roundtrip(tmp_path: Path):
    store = BenchmarkStore(tmp_path / "b.json")
    assert store.get("m.gguf") is None
    store.put_translation("M.gguf", 12.0)
    r = store.put_benchmark("m.gguf", 30.04, 800.0, 8192, "llama-server")
    assert r.gen_tps == 30.04 and r.translation_tps == 12.0  # i due valori convivono
    assert BenchmarkStore(tmp_path / "b.json").get("m.GGUF").best_tps == 30.04
    store.put_translation("solo.gguf", 0)  # nessun dato utile: niente salvataggio
    assert store.get("solo.gguf") is None


def test_run_benchmark_methods():
    gen, prompt, method = run_benchmark(TimedFake())
    assert (gen, prompt, method) == (31.5, 820.0, "llama-server")
    gen, prompt, method = run_benchmark(StreamingFake())
    assert method == "streaming" and gen > 0 and prompt > 0


def test_benchmark_prompt_formats():
    chat = benchmark_messages("chat", "it")
    assert chat[0]["role"] == "system" and "Italian" in chat[0]["content"] and chat[1]["content"] == BENCH_TEXT
    tg = benchmark_messages("translategemma", "de")
    assert len(tg) == 1 and "English (en) to German (de)" in tg[0]["content"]
