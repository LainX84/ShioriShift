"""Genera l'elenco di parole usato dal controllo ortografico (app/resources/wordlists/<lingua>.txt.gz).

Fonte: wordfreq (https://github.com/rspeer/wordfreq), lista «large». I dati di wordfreq sono
distribuiti con licenza CC BY-SA 4.0: l'elenco generato resta sotto la stessa licenza.

Uso:  pip install wordfreq  &&  python tools/build_wordlist.py it [en fr …]
"""

from __future__ import annotations

import gzip
from pathlib import Path
import re
import sys

OUT = Path(__file__).resolve().parents[1] / "app" / "resources" / "wordlists"
# solo parole fatte di lettere (niente numeri, sigle con punti, trattini o apostrofi)
WORD = re.compile(r"[^\W\d_]{2,}")


def build(code: str) -> Path:
    from wordfreq import top_n_list

    words = sorted({w for w in top_n_list(code, 10**7, wordlist="large") if WORD.fullmatch(w)})
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{code}.txt.gz"
    with gzip.GzipFile(path, "wb", compresslevel=9, mtime=0) as f:
        f.write("\n".join(words).encode("utf-8"))
    print(f"{code}: {len(words)} parole -> {path} ({path.stat().st_size // 1024} KB)")
    return path


if __name__ == "__main__":
    for lang in sys.argv[1:] or ["it"]:
        build(lang)
