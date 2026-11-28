from __future__ import annotations

import random
import re

from app.llm.base import GenParams, LLMClient

SEG = re.compile(r'<seg id="(\d+)">(.*?)</seg>', re.DOTALL)


def fake_translate(text: str) -> str:
    """'Traduzione' finta: aggiunge un prefisso alle parole mantenendo i tag."""
    parts = re.split(r"(<[^>]+>)", text)
    return "".join(p if p.startswith("<") else re.sub(r"([A-Za-z]+)", r"it_\1", p) for p in parts)


class FakeClient(LLMClient):
    name = "fake"
    context_size = 8192

    def __init__(self, chaos: float = 0.0, seed: int = 1) -> None:
        self.chaos = chaos
        self.rng = random.Random(seed)
        self.calls = 0

    def chat(self, messages, params: GenParams, cancel=None, on_token=None) -> str:
        self.calls += 1
        user = messages[-1]["content"]
        segs = SEG.findall(user.split("Translate into", 1)[-1]) if "Translate into" in user else SEG.findall(user)
        out = []
        for i, (sid, text) in enumerate(segs):
            r = self.rng.random()
            t = fake_translate(text)
            if r < self.chaos * 0.3:
                continue  # segmento perso
            if r < self.chaos * 0.6:
                t = re.sub(r"</?t\d+>|<x\d+/>", "", t)  # tag persi
            elif r < self.chaos * 0.8:
                t = t[: max(1, len(t) // 5)]  # troncato
            out.append(f'<seg id="{sid}">{t}</seg>')
        if on_token:
            on_token("x")
        return "Here you go:\n" + "\n".join(out)
