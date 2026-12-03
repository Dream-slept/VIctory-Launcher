"""V1.9.30 约定：预热探测走实际引擎、互斥回写配置、LSFG 默认关。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fg_support as fg          # noqa: E402
import victory_launcher as core  # noqa: E402


def _fake_exe(p: Path, size: int = 2_000_001) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"MZ" + b"\0" * (size - 2))
    return p


def test_engine_exe_for_prefers_layer_exe(tmp_path, monkeypatch):
    """bin\\victory.exe 是旧移植层，实际启动的是 bin\\nvidia\\victory.exe。"""
    monkeypatch.setattr(core, "is_pe", lambda *a, **k: True)
    base = _fake_exe(tmp_path / "bin" / "victory.exe", 8_092_160)
    layer = _fake_exe(tmp_path / "bin" / "nvidia" / "victory.exe", 11_559_424)
    assert core.engine_exe_for(base) == layer
    assert core.engine_exe_for(base, "nvidia") == layer


def test_engine_exe_for_falls_back_when_no_layer(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "is_pe", lambda *a, **k: True)
    base = _fake_exe(tmp_path / "bin" / "victory.exe")
    assert core.engine_exe_for(base) == base


def test_lsfg_default_off():
    assert fg.normalize_external({})["mode"] == "off"
    assert fg.normalize_external({"lossless_dir": r"E:\x"})["mode"] == "off"


def test_preload_and_warm_use_engine_exe():
    src = (ROOT / "victory_launcher.py").read_text(encoding="utf-8")
    assert src.count("exe = engine_exe_for(exe") >= 2, "preload 与 warm 都要换到实际引擎"


def test_exclusivity_writes_back_render_scale():
    """缩放归 1.00 必须同时写 cfg，否则重载后又按 0.85 取消原生档。"""
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    i = src.index("def _excl_apply_action")
    j = src.index("def _apply_exclusivity", i)
    body = src[i:j]
    assert 'self.g["render_scale"]' in body
    assert '["render_scale"] =' in body
