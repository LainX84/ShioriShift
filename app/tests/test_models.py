from app.llm.builtin import BuiltinLlamaClient
from app.models.catalog import recommend
from app.models.hardware import GPUInfo, HardwareInfo
from app.models.hub import HuggingFaceHub, RemoteFile


def test_recommendation_prefers_moe_on_8gb():
    hw = HardwareInfo("Windows", "cpu", 8, 32768, 20000, [GPUInfo("RTX 4060", "nvidia", 8188)])
    results = recommend(hw)
    top = next(r for r in results if r.recommended)
    assert top.model.is_moe and top.mode == "moe_hybrid"


def test_no_gpu_low_ram():
    hw = HardwareInfo("Windows", "cpu", 4, 8192, 4000, [])
    assert all(not r.model.params_b > 20 or not r.fits for r in recommend(hw))


def test_variant_grouping_and_pick():
    files = [RemoteFile("m-Q4_K_M.gguf", 10), RemoteFile("m-UD-Q4_K_M.gguf", 11), RemoteFile("big-Q8_0-00001-of-00002.gguf", 5),
             RemoteFile("big-Q8_0-00002-of-00002.gguf", 5), RemoteFile("mmproj-F16.gguf", 1)]
    groups = HuggingFaceHub.group_variants(files)
    assert set(groups) == {"m-Q4_K_M.gguf", "m-UD-Q4_K_M.gguf", "big-Q8_0.gguf"}
    assert len(groups["big-Q8_0.gguf"]) == 2


def test_builtin_command(tmp_path):
    model = tmp_path / "gemma-4-26B-A4B-it-UD-Q4_K_M.gguf"
    model.write_bytes(b"0")
    c = BuiltinLlamaClient(str(model), context_size=16384, n_cpu_moe=20, port=5555)
    cmd = c.build_command(tmp_path / "llama-server")
    assert "--n-cpu-moe" in cmd and "20" in cmd and "-ngl" not in cmd
    assert cmd[cmd.index("-c") + 1] == "16384"
    assert c.extra_body["chat_template_kwargs"] == {"enable_thinking": False}


def test_relocate_model_after_folder_rename(tmp_path):
    from app.models.hub import relocate_model

    llm = tmp_path / "ShioriShift" / "LLM"
    good = llm / "unsloth__gemma-GGUF" / "gemma-Q4_K_M.gguf"
    good.parent.mkdir(parents=True)
    good.write_bytes(b"GGUF")
    (llm / "altro").mkdir()
    (llm / "altro" / "gemma-Q4_K_M.gguf").write_bytes(b"GGUF")
    old = r"C:\Users\x\Visual Studio Code\LocalBook Translator\LLM\unsloth__gemma-GGUF\gemma-Q4_K_M.gguf"
    assert relocate_model(old, llm) == good  # preferisce la stessa sottocartella
    assert relocate_model(str(good), llm) == good  # percorso valido: invariato
    assert relocate_model(r"C:\vecchio\inesistente.gguf", llm) is None
    assert relocate_model("", llm) is None
