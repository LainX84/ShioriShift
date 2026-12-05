"""Catalogo di modelli GGUF adatti alla traduzione e stima di compatibilità con l'hardware.

Le dimensioni sono stime per la quantizzazione indicata (servono solo per il
suggerimento): il file reale viene letto da Hugging Face al momento del download.
I punteggi di qualità sono indicativi e riferiti a traduzioni letterarie verso
l'italiano e le principali lingue europee.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.i18n import t
from app.models.hardware import HardwareInfo


@dataclass(frozen=True, slots=True)
class CatalogModel:
    key: str
    name: str
    family: str
    repos: tuple[str, ...]  # repository HF in ordine di preferenza
    quant_patterns: tuple[str, ...]  # quantizzazioni preferite (sottostringhe del nome file)
    size_gb: float  # dimensione stimata del file con la quantizzazione preferita
    params_b: float  # parametri totali (miliardi)
    active_b: float  # parametri attivi per token (= params_b per i modelli densi)
    dense_gb: float  # parte "densa" (attention, embedding, esperti condivisi) da tenere in VRAM
    kv_mb_per_1k: float  # cache KV in MB ogni 1000 token di contesto (f16)
    quality: float  # 1-10 indicativo
    max_context: int
    notes: str
    thinking: str = "none"  # none | hybrid | reasoning  -> come disattivare il ragionamento
    tags: tuple[str, ...] = field(default_factory=tuple)
    prompt_format: str = "chat"  # chat | translategemma (vedi app/engine/translation_models.py)

    @property
    def is_moe(self) -> bool:
        return self.active_b < self.params_b * 0.6


CATALOG: list[CatalogModel] = [
    CatalogModel(
        key="gemma4-26b-a4b",
        name="Gemma 4 26B-A4B Instruct",
        family="Google Gemma 4",
        repos=("unsloth/gemma-4-26B-A4B-it-GGUF", "bartowski/google_gemma-4-26B-A4B-it-GGUF", "lmstudio-community/gemma-4-26B-A4B-it-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S", "IQ4_XS"),
        size_gb=16.9, params_b=25.8, active_b=3.8, dense_gb=1.8, kv_mb_per_1k=45, quality=9.0, max_context=262144,
        notes="MoE con 4B parametri attivi: qualità da modello grande a velocità da modello piccolo. Ottimo in italiano (140+ lingue). Scelta migliore per GPU da 8-12 GB con almeno 32 GB di RAM.",
        tags=("MoE", "multilingue"),
    ),
    CatalogModel(
        key="qwen36-35b-a3b",
        name="Qwen 3.6 35B-A3B",
        family="Alibaba Qwen 3.6",
        repos=("unsloth/Qwen3.6-35B-A3B-GGUF", "lmstudio-community/Qwen3.6-35B-A3B-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "UD-Q4_K_XL", "Q4_K_S"),
        size_gb=21.5, params_b=35.0, active_b=3.0, dense_gb=1.6, kv_mb_per_1k=20, quality=8.6, max_context=262144,
        notes="MoE con 3B attivi, molto veloce con offload degli esperti in RAM. Eccellente per giapponese/cinese → inglese/italiano. Il ragionamento viene disattivato automaticamente.",
        thinking="hybrid",
        tags=("MoE", "CJK"),
    ),
    CatalogModel(
        key="gpt-oss-20b",
        name="gpt-oss 20B",
        family="OpenAI gpt-oss",
        repos=("ggml-org/gpt-oss-20b-GGUF", "unsloth/gpt-oss-20b-GGUF"),
        quant_patterns=("mxfp4", "MXFP4", "Q4_K_M"),
        size_gb=12.1, params_b=21.0, active_b=3.6, dense_gb=1.2, kv_mb_per_1k=25, quality=7.2, max_context=131072,
        notes="MoE leggero (12 GB), entra quasi tutto in VRAM con 12-16 GB. Buona fedeltà, stile un po' meno naturale in italiano rispetto a Gemma.",
        thinking="reasoning",
        tags=("MoE",),
    ),
    CatalogModel(
        key="gemma4-31b",
        name="Gemma 4 31B Instruct",
        family="Google Gemma 4",
        repos=("unsloth/gemma-4-31B-it-GGUF", "bartowski/google_gemma-4-31B-it-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S", "IQ4_XS"),
        size_gb=18.8, params_b=30.7, active_b=30.7, dense_gb=18.8, kv_mb_per_1k=90, quality=9.4, max_context=262144,
        notes="Denso, la qualità più alta della famiglia. Consigliato solo con GPU da 24 GB o più (con meno VRAM è molto lento).",
        tags=("denso", "multilingue"),
    ),
    CatalogModel(
        key="gemma4-12b",
        name="Gemma 4 12B Instruct",
        family="Google Gemma 4",
        repos=("unsloth/gemma-4-12b-it-GGUF", "bartowski/gemma-4-12B-it-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S", "IQ4_XS"),
        size_gb=7.4, params_b=12.0, active_b=12.0, dense_gb=7.4, kv_mb_per_1k=60, quality=8.0, max_context=131072,
        notes="Denso, ottimo italiano. Con 8 GB di VRAM entra quasi tutto in GPU; con 12 GB è velocissimo.",
        tags=("denso", "multilingue"),
    ),
    CatalogModel(
        key="translategemma-12b",
        name="TranslateGemma 12B",
        family="Google TranslateGemma",
        repos=("mradermacher/translategemma-12b-it-GGUF", "42ailab/TranslateGemma-12B-GGUF"),
        quant_patterns=("Q4_K_M", "Q4_K_S", "IQ4_XS"),
        size_gb=7.4, params_b=12.0, active_b=12.0, dense_gb=7.4, kv_mb_per_1k=60, quality=7.6, max_context=8192,
        notes="Specializzato solo nella traduzione (Gemma 3). Usa il suo formato di prompt: un segmento alla volta, "
              "senza glossario né contesto della storia.",
        tags=("denso", "traduzione"),
        prompt_format="translategemma",
    ),
    CatalogModel(
        key="translategemma-4b",
        name="TranslateGemma 4B",
        family="Google TranslateGemma",
        repos=("mradermacher/translategemma-4b-it-GGUF",),
        quant_patterns=("Q6_K", "Q4_K_M", "Q8_0"),
        size_gb=3.2, params_b=4.0, active_b=4.0, dense_gb=3.2, kv_mb_per_1k=30, quality=6.6, max_context=8192,
        notes="Piccolo e veloce, specializzato solo nella traduzione. Un segmento alla volta, senza glossario né contesto.",
        tags=("denso", "traduzione"),
        prompt_format="translategemma",
    ),
    CatalogModel(
        key="qwen35-9b",
        name="Qwen 3.5 9B",
        family="Alibaba Qwen 3.5",
        repos=("unsloth/Qwen3.5-9B-GGUF", "lmstudio-community/Qwen3.5-9B-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S"),
        size_gb=5.7, params_b=9.0, active_b=9.0, dense_gb=5.7, kv_mb_per_1k=32, quality=7.2, max_context=262144,
        notes="Denso, entra interamente in 8 GB di VRAM con molto contesto: il più veloce tra quelli di qualità accettabile.",
        thinking="hybrid",
        tags=("denso", "veloce"),
    ),
    CatalogModel(
        key="gemma4-e4b",
        name="Gemma 4 E4B Instruct",
        family="Google Gemma 4",
        repos=("unsloth/gemma-4-E4B-it-GGUF", "bartowski/google_gemma-4-E4B-it-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S"),
        size_gb=4.9, params_b=8.0, active_b=4.0, dense_gb=4.9, kv_mb_per_1k=24, quality=6.2, max_context=131072,
        notes="Per PC senza GPU dedicata o con 4-6 GB di VRAM. Traduzioni comprensibili ma da rivedere.",
        tags=("leggero",),
    ),
    CatalogModel(
        key="qwen35-4b",
        name="Qwen 3.5 4B",
        family="Alibaba Qwen 3.5",
        repos=("unsloth/Qwen3.5-4B-GGUF", "lmstudio-community/Qwen3.5-4B-GGUF"),
        quant_patterns=("UD-Q4_K_M", "Q4_K_M", "Q4_K_S"),
        size_gb=2.8, params_b=4.0, active_b=4.0, dense_gb=2.8, kv_mb_per_1k=18, quality=5.2, max_context=262144,
        notes="Molto leggero: solo per hardware modesto o test rapidi.",
        thinking="hybrid",
        tags=("leggero",),
    ),
    CatalogModel(
        key="qwen35-122b-a10b",
        name="Qwen 3.5 122B-A10B",
        family="Alibaba Qwen 3.5",
        repos=("unsloth/Qwen3.5-122B-A10B-GGUF",),
        quant_patterns=("UD-Q3_K_XL", "Q3_K_M", "UD-Q4_K_M", "Q4_K_M"),
        size_gb=58.0, params_b=122.0, active_b=10.0, dense_gb=4.0, kv_mb_per_1k=30, quality=9.5, max_context=262144,
        notes="MoE di classe superiore: richiede almeno 64 GB di RAM (meglio 96). Qualità vicina ai modelli cloud.",
        thinking="hybrid",
        tags=("MoE", "grande"),
    ),
]


def find_catalog_model(key_or_filename: str) -> CatalogModel | None:
    low = key_or_filename.lower()
    for model in CATALOG:
        if model.key == low:
            return model
    # riconoscimento dal nome file scaricato
    best = None
    best_len = 0
    for model in CATALOG:
        stem = model.repos[0].split("/")[1].lower().replace("-gguf", "")
        # vince il nome più lungo (e quindi più specifico) contenuto nel nome del file
        if stem in low.replace("google_", "") and len(stem) > best_len:
            best, best_len = model, len(stem)
    return best


# ------------------------------------------------------------- compatibility
GPU_BW_GBS = 250.0  # banda VRAM prudente per GPU di fascia media
CPU_BW_GBS = 35.0  # banda RAM DDR4/DDR5 dual channel realistica
EFFICIENCY = 0.6


@dataclass(slots=True)
class FitResult:
    model: CatalogModel
    fits: bool
    mode: str  # gpu | moe_hybrid | partial | cpu | none
    gpu_share: float  # quota dei pesi in VRAM (0-1)
    est_tokens_s: float
    context: int
    score: float
    recommended: bool = False

    @property
    def mode_label(self) -> str:
        return t({
            "gpu": "Tutto in GPU",
            "moe_hybrid": "MoE: GPU + RAM",
            "partial": "Offload parziale",
            "cpu": "Solo CPU",
            "none": "Memoria insufficiente",
        }[self.mode])

    @property
    def speed_label(self) -> str:
        return speed_category(self.est_tokens_s) if self.fits else "—"


def speed_category(tps: float) -> str:
    if tps >= 25:
        return t("Molto veloce")
    if tps >= 12:
        return t("Veloce")
    if tps >= 6:
        return t("Discreta")
    if tps >= 3:
        return t("Lenta")
    return t("Molto lenta")


def evaluate(model: CatalogModel, hw: HardwareInfo, context: int = 8192) -> FitResult:
    vram = max(0.0, hw.vram_mb / 1024 - 0.6)  # margine per desktop/driver
    gpu = hw.best_gpu
    if gpu is not None and gpu.vendor == "apple":
        gpu_bw = 200.0
    else:
        gpu_bw = 250.0 if vram <= 9 else 400.0 if vram <= 13 else 550.0 if vram <= 17 else 850.0
    ram = max(0.0, hw.ram_mb / 1024 * 0.85 - 3.5)  # sistema operativo + applicazione
    kv = model.kv_mb_per_1k * context / 1000 / 1024 * 0.55  # cache q8_0
    overhead = 0.7
    size = model.size_gb
    active_bytes = size * model.active_b / model.params_b

    if size + kv + overhead > vram + ram:
        return FitResult(model, False, "none", 0.0, 0.0, context, -100)

    if vram <= 0.5:
        mode, gpu_share = "cpu", 0.0
        secs = active_bytes / CPU_BW_GBS
    elif size + kv + overhead <= vram:
        mode, gpu_share = "gpu", 1.0
        secs = active_bytes / gpu_bw
    elif model.is_moe and model.dense_gb + kv + overhead <= vram:
        mode = "moe_hybrid"
        expert_total = max(0.01, size - model.dense_gb)
        expert_gpu = max(0.0, vram - model.dense_gb - kv - overhead)
        cpu_frac = max(0.0, 1 - expert_gpu / expert_total)
        gpu_share = (model.dense_gb + expert_gpu) / size
        active_expert = max(0.0, active_bytes - model.dense_gb * 0.8)
        secs = (model.dense_gb * 0.8 + active_expert * (1 - cpu_frac)) / gpu_bw + active_expert * cpu_frac / CPU_BW_GBS
    else:
        mode = "partial"
        gpu_share = max(0.0, min(1.0, (vram - kv - overhead) / size))
        secs = active_bytes * gpu_share / gpu_bw + active_bytes * (1 - gpu_share) / CPU_BW_GBS
    tokens_s = EFFICIENCY / secs if secs > 0 else 0.0

    speed_bonus = 12 if tokens_s >= 15 else 6 if tokens_s >= 8 else 0 if tokens_s >= 4 else -20
    score = model.quality * 10 + speed_bonus
    return FitResult(model, True, mode, gpu_share, tokens_s, context, score)


def recommend(hw: HardwareInfo, context: int = 8192) -> list[FitResult]:
    results = [evaluate(m, hw, context) for m in CATALOG]
    results.sort(key=lambda r: (r.fits, r.score), reverse=True)
    for r in results:
        if r.fits and r.est_tokens_s >= 4:
            r.recommended = True
            break
    return results
