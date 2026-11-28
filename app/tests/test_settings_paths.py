import json
from pathlib import Path

from app.engine.translator import default_output_path
from app.settings import AppSettings, SettingsManager


def test_paths_saved_relative_and_survive_rename(tmp_path: Path):
    root = tmp_path / "LocalBook Translator"
    model = root / "LLM" / "unsloth__gemma-GGUF" / "gemma.gguf"
    outside = tmp_path / "Libri tradotti"
    mgr = SettingsManager(root / "config" / "settings.json")
    s = AppSettings()
    s.engine.model_path = str(model)
    s.output_dir = str(outside)
    s.last_folder = str(root / "example")
    mgr.save(s)

    raw = json.loads(mgr.path.read_text(encoding="utf-8"))
    assert raw["engine"]["model_path"] == "LLM/unsloth__gemma-GGUF/gemma.gguf"
    assert raw["last_folder"] == "example"
    assert raw["output_dir"] == str(outside)  # fuori dal programma: resta assoluto
    assert raw["engine"]["models_dir"] == ""

    renamed = tmp_path / "ShioriShift"
    root.rename(renamed)
    loaded = SettingsManager(renamed / "config" / "settings.json").load()
    assert Path(loaded.engine.model_path) == (renamed / "LLM" / "unsloth__gemma-GGUF" / "gemma.gguf").resolve()
    assert Path(loaded.last_folder) == (renamed / "example").resolve()
    assert loaded.output_dir == str(outside)


def test_absolute_paths_from_old_file_still_load(tmp_path: Path):
    mgr = SettingsManager(tmp_path / "config" / "settings.json")
    mgr.path.parent.mkdir(parents=True)
    other = tmp_path.parent / "altrove" / "m.gguf"
    mgr.path.write_text(json.dumps({"engine": {"model_path": str(other)}}), encoding="utf-8")
    assert mgr.load().engine.model_path == str(other)


def test_default_output_path_folder(tmp_path: Path):
    src = tmp_path / "libri" / "Magirevo v01.epub"
    assert default_output_path(src, "it") == tmp_path / "libri" / "Magirevo v01 [IT].epub"
    assert default_output_path(src, "it", tmp_path / "out") == tmp_path / "out" / "Magirevo v01 [IT].epub"
