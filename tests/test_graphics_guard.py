import graphics_guard as gg


def base_g():
    return {"dlss": "quality", "framegen": 2, "render_scale": 0.5,
            "native_1440p": False, "dlssg_sm86": False, "ray_tracing": False,
            "constant_ambient": True, "port_constants": False, "port_cbv": False}


def test_sm86_without_framegen_is_warn():
    g = base_g()
    g["dlssg_sm86"] = True
    g["framegen"] = 0
    res = gg.audit(g, {"mode": "off"}, {"console": "series-x"})
    assert res["level"] == "warn"
    assert any(i["code"] == "sm86_no_fg" for i in res["issues"])


def test_wrong_gpu_sm86_is_error():
    g = base_g()
    g["dlssg_sm86"] = True
    res = gg.audit(g, {"mode": "off"}, {"console": "series-x"},
                   {"series": "ada"})
    assert res["level"] == "error"
    assert any(i["code"] == "sm86_wrong_gpu" for i in res["issues"])


def test_series_s_30_percent_is_not_forced_to_625():
    g = base_g()
    g["render_scale"] = 0.30
    res = gg.audit(g, {"mode": "off"}, {"console": "series-s"})
    assert not any(i["code"] == "series_s_scale" for i in res["issues"])
    assert not any(i.get("fix", {}).get("graphics", {}).get("render_scale") == 0.625
                   for i in res["issues"])


def test_apply_safe_fixes_regression():
    g = base_g()
    g.update({"dlssg_sm86": True, "framegen": 0, "render_scale": 0.5})
    res = gg.audit(g, {"mode": "off"}, {"console": "series-s", "nvidia_perf_relay": True})
    ng, ne, nc = gg.apply_safe(res, g, {"mode": "off"}, {"nvidia_perf_relay": True})
    assert ng["framegen"] == 2
    # guard 不再把 50% 改成 62.5%；50% 由滑块层跳过。
    assert ng["render_scale"] == 0.5
    assert nc["nvidia_perf_relay"] is False


def test_double_framegen_and_ray_ambient():
    g = base_g()
    g["ray_tracing"] = True
    g["constant_ambient"] = True
    res = gg.audit(g, {"mode": "lsfg"}, {"console": "series-x"})
    codes = {i["code"] for i in res["issues"]}
    assert "double_framegen" in codes
    assert "ray_ambient" in codes
