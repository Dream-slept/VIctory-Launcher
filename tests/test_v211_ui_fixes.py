# coding: utf8
"""V2.1.1 现场修复回归：导出诊断、Win10 状态、运行态按钮、缩放跳 50%。"""
import ui_app
import download_progress
import nvidia_sdk_install
import play_log_diag
from fg_support import normalize_win10


def _fake_export_app(tmp_path):
    app = ui_app.App.__new__(ui_app.App)
    app.root_dir = tmp_path
    app.data_root = tmp_path
    app._last_run_log = None
    app._hw_cache = {}
    app.rt_report = lambda refresh=False: {
        "ok": True, "summary": "运行库完整", "problems": []}
    app.winfo_fpixels = lambda _: 96
    app.clipboard_clear = lambda: None
    app.clipboard_append = lambda _s: None
    app.log = lambda *a, **k: None
    return app


def test_export_diagnosis_has_datetime_and_utf8_bom(tmp_path, monkeypatch):
    """export_diagnosis 不能再在 datetime.now() 处 NameError。"""
    monkeypatch.setattr(ui_app.os, "startfile", lambda _p: None)
    app = _fake_export_app(tmp_path)
    out = app.export_diagnosis()
    assert out is not None and out.is_file()
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "记事本打开应为 UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    assert "诊断报告" in text
    assert "生成时间：" in text
    assert "运行库完整" in text


def test_find_logs_ignores_victory_settings(tmp_path):
    """F3：victory-settings.txt 是配置，不是 play 日志，不能拿它冒充诊断输入。"""
    (tmp_path / "victory-settings.txt").write_text("console=series-s\n",
                                                    encoding="utf-8")
    (tmp_path / "victorymenu-3640.log").write_text("hotkey\n", encoding="utf-8")
    (tmp_path / "victory_build_1946.log").write_text("build ok\n", encoding="utf-8")
    (tmp_path / "victory_file_list_final2.txt").write_text(
        "anti-cheat block\n", encoding="utf-8")
    assert play_log_diag.find_latest_log([tmp_path]) is None
    play = tmp_path / "victory-play.log"
    play.write_text("fps=48\n", encoding="utf-8")
    found = play_log_diag.find_latest_log([tmp_path])
    assert found is not None and found.name == "victory-play.log"


def test_win10_normalize_keeps_history_and_applied_state():
    raw = {"boost": False, "gamedvr_off": True, "mpo_fix": True,
           "hags_state": "on", "hags_applied_at": "2026-12-01 10:00:00",
           "history": [{"action": f"动作{i}", "ok": True} for i in range(25)]}
    out = normalize_win10(raw)
    assert out["boost"] is False
    assert out["gamedvr_off"] is True
    assert out["mpo_fix"] is True
    assert out["hags_state"] == "on"
    assert len(out["history"]) == 20
    assert out["history"][-1]["action"] == "动作24"


def test_win10_advice_is_explicit_open_or_close():
    app = ui_app.App.__new__(ui_app.App)
    app.cfg = {"layer": "nvidia", "hw_result": {"gpu": "NVIDIA GeForce RTX 4060"}}
    assert app._w10_advice("hags").startswith("建议：开")
    assert app._w10_advice("mpo").startswith("建议：开")
    assert app._w10_advice("dvr").startswith("建议：关")
    assert app._w10_advice("hags", True).startswith("建议：保持开启")
    assert app._w10_advice("mpo", "off").startswith("建议：保持关闭")
    assert app._w10_advice("dvr", False).startswith("建议：保持关闭")
    app.cfg = {"layer": "fox", "hw_result": {"gpu": "AMD Radeon RX 6600"}}
    assert app._w10_advice("hags").startswith("建议：开")


class _FakeButton:
    def __init__(self):
        self.style = ""
        self.text = ""
        self.enabled = None

    def theme(self, value):
        self.style = value

    def label(self, value):
        self.text = value

    def set_enabled(self, value):
        self.enabled = bool(value)


def test_running_state_switches_launch_green_and_end_red():
    app = ui_app.App.__new__(ui_app.App)
    app._game_active = False
    app._game_pid = 0
    app._closing = False
    app.btn_launch = _FakeButton()
    app.btn_end_game = _FakeButton()
    app._hide_overlays_for_game = lambda: None
    app._flush_game_deferred = lambda: None
    app._start_game_btn_anim = lambda: None
    app._stop_game_btn_anim = lambda: None
    app.after = lambda _ms, _fn=None: None
    app.log = lambda *a, **k: None

    app._set_game_active(True, 4321)
    assert app.btn_launch.style == "success"
    assert "游戏正在运行" in app.btn_launch.text
    assert app.btn_end_game.style == "danger_bright"
    assert app.btn_end_game.enabled is True

    app._set_game_active(False)
    assert app.btn_launch.style == "primary"
    assert app.btn_launch.text.startswith("▶")
    assert app.btn_end_game.enabled is False


def test_render_scale_skips_exactly_fifty_percent():
    assert ui_app.App._next_scale(0.50, 0.49) == 0.51
    assert ui_app.App._next_scale(0.50, 0.51) == 0.49
    assert ui_app.App._next_scale(0.29, 0.30) == 0.30
    assert ui_app.App._next_scale(1.20, 0.90) == 1.00


def test_component_progress_writes_recv_total_and_speed(tmp_path):
    """F1：进度 JSON 必须带 recv/total；首个采样窗口不能谎报 0.0 B/s。"""
    p = tmp_path / "nvidia_sdk_progress.json"
    # 这里必须能接受 5 个参数：旧版重复定义的三参数 _write_progress 会把它盖掉。
    nvidia_sdk_install._write_progress(p, 42, "下载中", 524288, 2097152)
    data = download_progress.read_progress(p)
    assert data["recv"] == 524288
    assert data["total"] == 2097152
    text = download_progress.describe(data)
    assert "0.5/2.0 MB" in text
    assert "速度统计中" in text
    assert "0.0 B/s" not in text
    assert "MB/s" in download_progress.describe(
        {"pct": 60, "stage": "下载中", "recv": 1048576,
         "total": 2097152, "speed": 1048576})


def test_win10_refresh_does_not_rescan_lsfg(tmp_path, monkeypatch):
    """F5：Win10 的“重新检测”只读注册表，不调 find_lossless/全盘扫描。"""
    calls = []

    class _Label:
        def configure(self, **kwargs):
            pass

    class _Thread:
        def __init__(self, target=None, name=None, daemon=None):
            self.target = target

        def start(self):
            if self.target:
                self.target()

    app = ui_app.App.__new__(ui_app.App)
    app.root_dir = tmp_path
    app.w10_status = _Label()
    app._w10_busy = False
    app.ui = lambda fn: fn()
    app._record_w10_state = lambda _w: None
    app._render_win10 = lambda _w: calls.append("rendered")
    monkeypatch.setattr(ui_app.threading, "Thread", _Thread)
    monkeypatch.setattr(ui_app.fg, "win10_report", lambda _d: {"is_win10": True})
    monkeypatch.setattr(ui_app.fg, "find_lossless",
                        lambda *a, **k: calls.append("find_lossless"))
    app._refresh_win10_only(True)
    assert "rendered" in calls
    assert "find_lossless" not in calls


class _ValueWidget:
    def __init__(self):
        self.values = {}

    def configure(self, **kwargs):
        self.values.update(kwargs)


class _ProcRunning:
    def poll(self):
        return None


def test_download_poll_updates_dlss_bar_with_percent(tmp_path):
    """F1：DLSS 自己的进度条按 JSON pct 走，而不是按已落盘 DLL 个数。"""
    p = tmp_path / "nvidia-progress.json"
    nvidia_sdk_install._write_progress(p, 45, "下载中", 9437184, 20971520)
    app = ui_app.App.__new__(ui_app.App)
    app._comp_kind = "nvidia"
    app._comp_proc = _ProcRunning()
    app._comp_progress = p
    app.comp_pb = _ValueWidget()
    app.comp_stage = _ValueWidget()
    app.dlss_pb = _ValueWidget()
    app.dlss_stage = _ValueWidget()
    app.fsr_pb = _ValueWidget()
    app.after = lambda _ms, _fn=None: None
    app._poll_component_download()
    assert app.dlss_pb.values.get("value") == 45
    assert app.dlss_pb.values.get("maximum") == 100
    assert "45%" in app.dlss_stage.values.get("text", "")
    assert "9.0/20.0 MB" in app.dlss_stage.values.get("text", "")


def test_critical_diagnosis_stays_red_even_if_fps_is_high():
    app = ui_app.App.__new__(ui_app.App)
    assert app._diag_fps_color({"fps": 60}, "critical") == ui_app.RED
    assert app._diag_fps_color({"fps": 60}, "warn") == ui_app.GREEN
    assert app._diag_fps_color({}, "unknown") == ui_app.TXT3


def test_unknown_launcher_log_says_no_play_log(tmp_path):
    app = ui_app.App.__new__(ui_app.App)
    app._play_diag_busy = True
    app.play_diag_lbl = _ValueWidget()
    app.play_diag_apply_btn = _ValueWidget()
    app.log = lambda *a, **k: None
    app._finish_play_diag(
        {"info": {}, "diag": {"severity": "unknown"},
         "path": str(tmp_path / "launcher.log")}, "")
    assert "只找到启动器/工具日志" in app.play_diag_lbl.values.get("text", "")


def test_hw_probe_runs_once_per_game_dir(tmp_path, monkeypatch):
    """F2：连续切页/连点自动识别只跑一次硬件探测；force 才重跑。"""
    import threading
    calls = []
    monkeypatch.setattr(ui_app.hwcheck, "check",
                        lambda *a, **k: (calls.append(1), {"rows": []})[1])
    app = ui_app.App.__new__(ui_app.App)
    app._hw_probe_lock = threading.Lock()
    app._hw_probe_cache = None
    for _ in range(5):
        app._probe_hw_once(tmp_path)
    assert len(calls) == 1
    app._probe_hw_once(tmp_path, force=True)
    assert len(calls) == 2
