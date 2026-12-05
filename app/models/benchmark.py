"""Velocità misurate dei modelli (al posto delle stime del catalogo).

Due fonti, salvate in config/benchmarks.json per nome del modello:
* benchmark esplicito: un prompt fisso da ~450 token e una risposta da ~160 token;
  con il motore integrato si leggono i tempi esatti di llama-server (elaborazione del
  prompt e generazione separate), con gli altri provider si misura lo streaming;
* traduzioni reali: alla fine di ogni libro si salva la velocità effettiva ottenuta
  (token generati / tempo totale delle richieste, attese del prompt incluse).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any

from app.llm.base import GenParams, LLMClient, LLMTruncated
from app.paths import atomic_write_text

log = logging.getLogger(__name__)

BENCH_TEXT = (
    "The carriage rolled to a stop in front of the academy gates, and for a moment nobody moved. Anisphia pressed her "
    "face to the window like a child, counting the towers aloud, while Euphyllia sat perfectly still with her hands "
    "folded in her lap, the very picture of a noble daughter who had been told since birth that composure was a weapon. "
    "“You are going to embarrass both of us,” she said quietly, without looking up. “I am going to make "
    "history,” Anisphia replied, already reaching for the door. Outside, the morning air smelled of rain and "
    "old stone. Students in dark blue uniforms drifted across the courtyard in small, careful groups, and every one of "
    "them seemed to know exactly where to stand and whom to greet first. The princess, of course, knew none of it, and "
    "cared even less. She had spent the last three nights awake in her workshop, chasing an idea about how mana could "
    "be stored in crystal the way water is stored in a jar, and she was certain, absolutely certain, that the answer "
    "was hidden somewhere in the academy library. If anyone tried to stop her, she would simply explain that magic was "
    "not a privilege of birth but a tool, like a hammer or a plough, and that tools were meant to be used by everyone. "
    "Euphyllia sighed, gathered her skirts, and followed her out into the light."
)
BENCH_TOKENS = 160


@dataclass(slots=True)
class BenchResult:
    gen_tps: float = 0.0  # token generati al secondo (benchmark)
    prompt_tps: float = 0.0  # token di prompt elaborati al secondo (benchmark)
    translation_tps: float = 0.0  # velocità effettiva durante l'ultima traduzione reale
    measured_at: float = 0.0
    translated_at: float = 0.0
    context: int = 0
    method: str = ""  # "llama-server" | "streaming"

    @property
    def best_tps(self) -> float:
        """Valore da mostrare al posto della stima: benchmark se c'è, altrimenti la traduzione reale."""
        return self.gen_tps or self.translation_tps


class BenchmarkStore:
    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            from app.paths import config_dir

            path = config_dir() / "benchmarks.json"
        self.path = path
        self._lock = threading.Lock()

    @staticmethod
    def key(model_name: str) -> str:
        return model_name.strip().lower()

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def get(self, model_name: str) -> BenchResult | None:
        raw = self._read().get(self.key(model_name))
        if not isinstance(raw, dict):
            return None
        names = {f.name for f in fields(BenchResult)}
        try:
            return BenchResult(**{k: v for k, v in raw.items() if k in names})
        except TypeError:
            return None

    def _update(self, model_name: str, **values: Any) -> BenchResult:
        with self._lock:
            data = self._read()
            current = self.get(model_name) or BenchResult()
            for k, v in values.items():
                setattr(current, k, v)
            data[self.key(model_name)] = asdict(current)
            atomic_write_text(self.path, json.dumps(data, indent=2, ensure_ascii=False))
            return current

    def put_benchmark(self, model_name: str, gen_tps: float, prompt_tps: float, context: int, method: str) -> BenchResult:
        return self._update(model_name, gen_tps=round(gen_tps, 2), prompt_tps=round(prompt_tps, 2),
                            measured_at=time.time(), context=context, method=method)

    def put_translation(self, model_name: str, tps: float) -> BenchResult | None:
        if tps <= 0:
            return None
        return self._update(model_name, translation_tps=round(tps, 2), translated_at=time.time())


def benchmark_messages(prompt_format: str, target_code: str = "it") -> list[dict[str, str]]:
    from app.engine.languages import find_language

    tgt = find_language(target_code)
    if prompt_format == "translategemma":
        from app.engine.translation_models import translategemma_prompt

        return [{"role": "user", "content": translategemma_prompt(find_language("en"), tgt, BENCH_TEXT)}]
    return [
        {"role": "system", "content": f"You are a literary translator. Translate the user's text into {tgt.english}. "
                                      "Output only the translation."},
        {"role": "user", "content": BENCH_TEXT},
    ]


def run_benchmark(client: LLMClient, prompt_format: str = "chat", target_code: str = "it",
                  cancel: threading.Event | None = None) -> tuple[float, float, str]:
    """Restituisce (token generati/s, token di prompt/s, metodo). Il client deve essere già avviato."""
    from app.engine.translator import estimate_tokens

    messages = benchmark_messages(prompt_format, target_code)
    timed = getattr(client, "timed_chat", None)
    if callable(timed):  # motore integrato: tempi esatti di llama-server
        timings = timed(messages, GenParams(temperature=0.0, max_tokens=BENCH_TOKENS))
        gen, prompt = float(timings.get("predicted_per_second") or 0), float(timings.get("prompt_per_second") or 0)
        if gen > 0:
            return gen, prompt, "llama-server"

    stamps: list[float] = []

    def on_token(_: str) -> None:
        stamps.append(time.monotonic())

    start = time.monotonic()
    try:
        text = client.chat(messages, GenParams(temperature=0.0, max_tokens=BENCH_TOKENS), cancel=cancel, on_token=on_token)
    except LLMTruncated as exc:  # il limite di BENCH_TOKENS è voluto: conta il testo generato
        text = exc.partial
    end = time.monotonic()
    out_tokens = max(len(stamps), estimate_tokens(text))
    prompt_tokens = sum(estimate_tokens(m["content"]) for m in messages)
    if len(stamps) >= 8:  # streaming vero: il primo token separa prompt e generazione
        first = stamps[0]
        gen = (out_tokens - 1) / max(end - first, 1e-3)
        prompt = prompt_tokens / max(first - start, 1e-3)
    else:  # risposta in un blocco solo: velocità complessiva
        gen = out_tokens / max(end - start, 1e-3)
        prompt = 0.0
    return gen, prompt, "streaming"
