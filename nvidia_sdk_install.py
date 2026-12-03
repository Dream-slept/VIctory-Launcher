"""NVIDIA Streamline 组件下载器（进程内，不经过 PowerShell）。

旧版 get-nvidia-sdks.ps1 带 Invoke-WebRequest/curl + 解压逻辑，被国内杀软
按“下载者”启发式误报，文件会被直接删掉。这里用启动器已有的 Http/download
在 Python 进程内下载，只保留官方 zip 的 SHA-256 白名单，不再释放/执行脚本。

官方 zip 约 263 MB，但运行时只需要 8 个 DLL（约 66 MB 解压）。优先
用 remote_zip 按 HTTP Range 只取这 8 个条目（压缩后约 35 MB）；镜像不支持
Range 或按需读取失败时，才回退整包下载。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from remote_zip import RangeNotSupported, RemoteZip, RemoteZipError
from version import APP_VERSION

EXPECTED = {
    "sl.interposer.dll": "b1d7395aebd7b9722841d64dcf7433680020b6a8e421f851c16d5ba0c2182edf",
    "sl.common.dll": "38eea3b4209afc455636ea372b5933d65fcc13becec6c84d101dcfc4d8648f75",
    "sl.dlss.dll": "18871eea87c90345da97d8109faa81ea7d5840e8d99b51b55b0e46cfa177f84e",
    "sl.dlss_g.dll": "3ed9538df724993bea8a050195a6a78b9c8c8a566d5b05ade477aab3c390e90f",
    "sl.reflex.dll": "443577e869352436ff7ec8f4d9c90418d3e95368436ce219261e0f4f07a38122",
    "sl.pcl.dll": "5698c38e722318681f215c9fe68e45b9bedd51378acc699d8eee26e961e57770",
    "nvngx_dlss.dll": "d00b5b0ab29c3ca101b70c3a5ecb3a01b7ef33766a3383a28a18623083e6123e",
    "nvngx_dlssg.dll": "8d59d49b36410dd6b62fef2503a5871d347415bd85d943fa0848563a95dd50c7",
}
TAG = "v2.14.16"
DIRECT = (f"https://github.com/NVIDIA-RTX/Streamline/releases/download/"
          f"{TAG}/streamline-sdk-{TAG}.zip")
MIRRORS = (
    "https://gh-proxy.com/" + DIRECT,
    "https://gh-proxy.org/" + DIRECT,
    "https://ghfast.top/" + DIRECT,
    "https://ghproxy.net/" + DIRECT,
    DIRECT,
)
# 下载源选择。auto 按原顺序自动换线；指定源只走该源，
# 避免用户选了“GitHub 直连”却被悄悄切回镜像。
MIRROR_OPTIONS = (
    ("auto", "自动（推荐，失败自动换线）"),
    ("gh-proxy.com", "gh-proxy.com（国内加速）"),
    ("gh-proxy.org", "gh-proxy.org（国内加速）"),
    ("ghfast.top", "ghfast.top（国内加速）"),
    ("ghproxy.net", "ghproxy.net（国内加速）"),
    ("github", "GitHub 直连（需要网络）"),
)
MIRROR_LABEL_TO_KEY = {label: key for key, label in MIRROR_OPTIONS}
MIRROR_KEY_TO_LABEL = {key: label for key, label in MIRROR_OPTIONS}


def mirrors_for(source: str = "auto") -> tuple[str, ...]:
    """把 UI 选择映射成实际 URL 顺序。未知值退回自动。"""
    key = str(source or "auto").strip()
    if key in MIRROR_KEY_TO_LABEL:
        pass
    elif key in MIRROR_LABEL_TO_KEY:
        key = MIRROR_LABEL_TO_KEY[key]
    else:
        key = "auto"
    if key == "auto":
        return MIRRORS
    if key == "github":
        return (DIRECT,)
    for url in MIRRORS:
        if key and key in url:
            return (url,)
    return MIRRORS


def _sdk_dir(target: Path) -> Path:
    return Path(target) / "Streamline" / "bin" / "x64"


def _sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _ProgressMeter:
    """把累计收到字节换算成 MB/s。

    4 线程分段下载时 recv 是各段已收字节之和，天然单调递增；只有换镜像/
    重试时才可能回退，此时重置采样，不把负数速度写进 JSON。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._last_t = 0.0
        self._last_recv = 0
        self._speed = 0.0

    def speed(self, recv: int) -> float:
        now = time.monotonic()
        recv = max(0, int(recv or 0))
        with self._lock:
            if recv <= 0:
                self._last_t = now
                self._last_recv = 0
                self._speed = 0.0
                return 0.0
            if self._last_t <= 0 or recv < self._last_recv:
                self._last_t = now
                self._last_recv = recv
                self._speed = 0.0
                return 0.0
            dt = now - self._last_t
            if dt < 0.25:
                return self._speed
            inst = max(0.0, (recv - self._last_recv) / dt)
            # 300ms 采样 + EMA：既跟得上速度变化，又不会数字乱跳。
            self._speed = inst if self._speed <= 0 else (self._speed * 0.65 + inst * 0.35)
            self._last_t = now
            self._last_recv = recv
            return self._speed


_METERS: dict[str, _ProgressMeter] = {}
_METERS_LOCK = threading.Lock()


def _meter_for(path: Path | None) -> _ProgressMeter:
    key = str(path or "")
    with _METERS_LOCK:
        meter = _METERS.get(key)
        if meter is None:
            meter = _ProgressMeter()
            _METERS[key] = meter
        return meter


def _write_progress(path: Path | None, pct: float, stage: str,
                    recv: int = 0, total: int = 0) -> None:
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        recv = max(0, int(recv or 0))
        total = max(0, int(total or 0))
        speed = _meter_for(path).speed(recv if total else 0)
        payload = {"pct": max(0.0, min(100.0, float(pct))),
                   "stage": stage,
                   "recv": recv,
                   "total": total,
                   "speed": round(float(speed), 1),
                   "at": time.time()}
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _authenticode_ok(path: Path) -> bool:
    """校验 Windows Authenticode；不是 Windows 时跳过。

    SHA-256 白名单已经能防住换包；这里再加一层签名校验，避免把“哈希对但
    证书链坏了/被替换”的文件当成可安装。国内镜像只是传输层，文件本身仍必须
    是 NVIDIA 签名的那一份。
    """
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        class WINTRUST_FILE_INFO(ctypes.Structure):
            _fields_ = [("cbStruct", wintypes.DWORD),
                        ("pcwszFilePath", wintypes.LPCWSTR),
                        ("hFile", wintypes.HANDLE),
                        ("pgKnownSubject", ctypes.POINTER(GUID))]

        class WINTRUST_DATA(ctypes.Structure):
            _fields_ = [("cbStruct", wintypes.DWORD),
                        ("pPolicyCallbackData", ctypes.c_void_p),
                        ("pSIPClientData", ctypes.c_void_p),
                        ("dwUIChoice", wintypes.DWORD),
                        ("fdwRevocationChecks", wintypes.DWORD),
                        ("dwUnionChoice", wintypes.DWORD),
                        ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
                        ("dwStateAction", wintypes.DWORD),
                        ("hWVTStateData", wintypes.HANDLE),
                        ("pwszURLReference", wintypes.LPWSTR),
                        ("dwProvFlags", wintypes.DWORD),
                        ("dwUIContext", wintypes.DWORD)]

        action = GUID(0x00AAC56B, 0xCD44, 0x11D0,
                      (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
        info = WINTRUST_FILE_INFO()
        info.cbStruct = ctypes.sizeof(info)
        info.pcwszFilePath = str(Path(path).resolve())
        data = WINTRUST_DATA()
        data.cbStruct = ctypes.sizeof(data)
        data.dwUIChoice = 2          # WTD_UI_NONE
        data.fdwRevocationChecks = 0  # WTD_REVOKE_NONE
        data.dwUnionChoice = 1       # WTD_CHOICE_FILE
        data.dwProvFlags = 0x1000    # WTD_CACHE_ONLY_URL_RETRIEVAL
        data.pFile = ctypes.pointer(info)
        fn = ctypes.windll.wintrust.WinVerifyTrust
        fn.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.c_void_p]
        fn.restype = ctypes.c_long
        return fn(None, ctypes.byref(action), ctypes.byref(data)) == 0
    except Exception:
        return False


def _open_range(url: str, start: int, end: int, use_proxy: bool):
    headers = {
        "User-Agent": f"VictoryLauncher/{APP_VERSION} (+win)",
        "Accept-Encoding": "identity",
        "Connection": "close",
        "Range": f"bytes={start}-{end}",
    }
    req = urllib.request.Request(url, headers=headers)
    if use_proxy:
        return urllib.request.urlopen(req, timeout=60)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=60)


def _probe_remote_zip(url: str, use_proxy: bool) -> int:
    with _open_range(url, 0, 0, use_proxy) as resp:
        if int(getattr(resp, "status", 200) or 200) != 206:
            raise RangeNotSupported("镜像不支持 Range")
        cr = str(resp.headers.get("Content-Range") or "")
        if "/" not in cr:
            raise RangeNotSupported("镜像没有返回 Content-Range")
        try:
            total = int(cr.rsplit("/", 1)[-1])
        except Exception as exc:
            raise RangeNotSupported(f"Content-Range 无效：{cr}") from exc
    if total < 1024 * 1024:
        raise RemoteZipError("远端 zip 太小")
    return total


def _remote_fetch(url: str, use_proxy: bool):
    def fetch(start: int, end: int) -> bytes:
        with _open_range(url, start, end, use_proxy) as resp:
            if int(getattr(resp, "status", 200) or 200) != 206:
                raise RangeNotSupported("镜像不支持 Range")
            data = resp.read()
        if len(data) != end - start + 1:
            raise RemoteZipError(
                f"Range 长度不符：{len(data)} != {end - start + 1}")
        return data
    return fetch


def _write_manifest(target: Path, source: str, mode: str,
                    package_bytes: int = 0, download_bytes: int = 0) -> None:
    manifest = {
        "version": TAG,
        "source": source,
        "mode": mode,
        "package_bytes": int(package_bytes or 0),
        "download_bytes": int(download_bytes or 0),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "complete": True,
        "files": [{"name": n, "sha256": h} for n, h in EXPECTED.items()],
    }
    (Path(target) / "nvidia-sdk-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _install_minimal(url: str, target: Path, progress_file: Path | None,
                     log=None, use_proxy: bool = True) -> None:
    """只下 8 个运行时 DLL，约 35 MB；不拉 263 MB 整包。"""
    target = Path(target)
    total_zip = _probe_remote_zip(url, use_proxy)
    rz = RemoteZip(_remote_fetch(url, use_proxy), total_zip)
    entries = rz.entries()
    picked = {}
    for name in EXPECTED:
        entry = entries.get(f"bin/x64/{name}")
        if entry is None:
            raise RemoteZipError(f"官方 zip 缺少 DLL：{name}")
        picked[name] = entry
    total = sum(e.compressed_size for e in picked.values())
    sdk = _sdk_dir(target)
    sdk.mkdir(parents=True, exist_ok=True)
    cache = target / ".download" / "remote"
    cache.mkdir(parents=True, exist_ok=True)
    _write_progress(progress_file, 0,
                    f"按需下载 {len(picked)} 个 DLL（{total / 1048576:.1f} MB）",
                    recv=0, total=total)
    done = 0
    for i, (name, entry) in enumerate(picked.items(), 1):
        raw = cache / f"{name}.part"
        dest = sdk / name

        def on_bytes(n: int, base: int = done) -> None:
            _write_progress(progress_file, (base + n) * 78.0 / max(1, total),
                            f"按需下载 {name}", recv=base + n, total=total)

        rz.extract(entry, dest, raw, progress=on_bytes)
        got = _sha256(dest)
        if got != EXPECTED[name]:
            dest.unlink(missing_ok=True)
            raw.unlink(missing_ok=True)
            raise RemoteZipError(f"{name} SHA-256 不匹配（{got[:12]}…）")
        if not _authenticode_ok(dest):
            dest.unlink(missing_ok=True)
            raw.unlink(missing_ok=True)
            raise RemoteZipError(f"{name} 签名校验未通过")
        done += entry.compressed_size
        _write_progress(progress_file, 78 + 20 * i / len(picked),
                        f"校验并安装 {name}（{i}/{len(picked)}）",
                        recv=done, total=total)
    if not complete(target):
        raise RemoteZipError("按需安装后校验未通过")
    lic = entries.get("license.txt") or entries.get("Streamline/license.txt")
    if lic is not None:
        lic_path = target / "Streamline" / "license.txt"
        lic_path.parent.mkdir(parents=True, exist_ok=True)
        rz.extract(lic, lic_path, cache / "license.txt.part")
    shutil.rmtree(target / ".download", ignore_errors=True)
    _write_manifest(target, url, "range", total_zip, total)
    _write_progress(progress_file, 100,
                    f"组件安装完成（按需 {total / 1048576:.1f} MB）")
    if log:
        log(f"NVIDIA 按需下载完成：{total / 1048576:.1f} MB / 整包 "
            f"{total_zip / 1048576:.1f} MB")


def complete(target: Path) -> bool:
    sdk = _sdk_dir(target)
    try:
        for name, want in EXPECTED.items():
            p = sdk / name
            if not p.is_file() or p.stat().st_size < 1:
                return False
            if _sha256(p) != want:
                return False
            if not _authenticode_ok(p):
                return False
        return True
    except Exception:
        return False


def _extract(zip_path: Path, target: Path, progress: Path | None) -> None:
    sdk = _sdk_dir(target)
    sdk.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        members = {}
        for n in zf.namelist():
            rel = n.replace("\\", "/").lstrip("/")
            if (n.lower().endswith(".dll") and rel.startswith("bin/x64/")
                    and rel.count("/") == 2):
                members[Path(n).name] = n
        missing = [n for n in EXPECTED if n not in members]
        if missing:
            raise RuntimeError("官方 zip 缺少 DLL：" + ", ".join(missing))
        for i, (name, want) in enumerate(EXPECTED.items(), 1):
            info = zf.getinfo(members[name])
            tmp = sdk / (name + ".tmp")
            with zf.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            got = _sha256(tmp)
            if got != want:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"{name} SHA-256 不匹配（{got[:12]}…），已拒绝")
            os.replace(tmp, sdk / name)
            _write_progress(progress, 80 + 20 * i / len(EXPECTED),
                            f"校验并安装 {name}（{i}/{len(EXPECTED)}）")
        license_name = next((n for n in zf.namelist()
                             if n.lower().endswith("/license.txt")
                             and n.count("/") == 1), "")
        if license_name:
            lic = Path(target) / "Streamline" / "license.txt"
            lic.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(license_name) as src, open(lic, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _parallel_download(url: str, dest: Path, progress_file: Path | None,
                       parts: int = 4, use_proxy: bool = True) -> None:
    """4 条连接分段下 zip；国内公益代理单连接常只有 0.8 MB/s。

    每条连接都按 use_proxy 决定是否走系统代理；代理坏掉时由
    install() 再以直连重试，不再写死“绕过代理”。
    """
    import threading
    import urllib.request
    import victory_launcher as vl

    def open_range(a: int, b: int):
        h = vl.Http(use_proxy=use_proxy).headers()
        h["Range"] = f"bytes={a}-{b}"
        req = urllib.request.Request(url, headers=h)
        return vl.Http(use_proxy=use_proxy).open(req, 30)

    total = 0
    try:
        with open_range(0, 0) as r:
            cr = str(r.headers.get("Content-Range") or "")
            total = int(cr.rsplit("/", 1)[-1]) if "/" in cr else int(
                r.headers.get("Content-Length") or 0)
    except Exception:
        total = 0
    if total < 8 << 20:
        vl.download(url, dest, vl.Http(use_proxy=use_proxy), progress=lambda d, t: _write_progress(
            progress_file, (d * 80.0 / t) if t else 0, "下载 NVIDIA Streamline",
            recv=d, total=t), retries=3)
        return
    count = max(2, min(6, int(parts)))
    chunk = (total + count - 1) // count
    done = [0] * count
    errors = []
    lock = threading.Lock()
    tmp_parts = [dest.with_suffix(dest.suffix + f".part{i}") for i in range(count)]
    _write_progress(progress_file, 0, "下载 NVIDIA Streamline（分段准备）",
                    recv=0, total=total)

    def worker(i: int):
        a = i * chunk
        b = min(total - 1, a + chunk - 1)
        try:
            with open_range(a, b) as r, open(tmp_parts[i], "wb") as f:
                if getattr(r, "status", 200) != 206 and i > 0:
                    raise RuntimeError("镜像不支持 Range")
                while True:
                    buf = r.read(1 << 20)
                    if not buf:
                        break
                    f.write(buf)
                    with lock:
                        done[i] += len(buf)
                        recv_now = sum(done)
                        _write_progress(progress_file,
                                        (recv_now * 80.0 / total),
                                        f"下载 NVIDIA Streamline（{count} 线程）",
                                        recv=recv_now, total=total)
            if tmp_parts[i].stat().st_size != b - a + 1:
                raise RuntimeError(f"分段 {i} 长度不符")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True)
               for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        if errors:
            raise RuntimeError(str(errors[0]))
        with open(dest, "wb") as out:
            for p in tmp_parts:
                with open(p, "rb") as src:
                    shutil.copyfileobj(src, out, 1 << 20)
        if dest.stat().st_size != total:
            raise RuntimeError("合并后的 zip 长度不符")
    finally:
        for p in tmp_parts:
            p.unlink(missing_ok=True)


def install(target: Path, progress_file: Path | None = None, log=None,
            source: str = "auto") -> None:
    target = Path(target)
    if complete(target):
        _write_progress(progress_file, 100, "组件已存在且 SHA-256 正确")
        return
    import urllib.request
    import victory_launcher as vl
    try:
        proxy_on = bool(urllib.request.getproxies())
    except Exception:
        proxy_on = False
    # 固定缓存目录：换镜像/重试时保留 .part，断点续传不再从头下 263 MB。
    cache = target / ".download"
    cache.mkdir(parents=True, exist_ok=True)
    zip_path = cache / f"streamline-{TAG}.zip"
    last = None
    mirrors = mirrors_for(source)
    for idx, url in enumerate(mirrors, 1):
        policies = [True] + ([False] if proxy_on else [])
        for use_proxy in policies:
            try:
                _write_progress(progress_file, 0,
                                f"连接下载源 {idx}/{len(mirrors)}"
                                + ("（代理）" if use_proxy else "（直连）"))
                if log:
                    log(f"NVIDIA 组件下载源 {idx}/{len(mirrors)}"
                        f"{'（系统代理）' if use_proxy else '（直连）'}："
                        f"{url.split('/', 3)[2] if '://' in url else url}")

                # 先按需取 8 个 DLL（约 35 MB），失败再回退整包。
                try:
                    _install_minimal(url, target, progress_file, log=log,
                                     use_proxy=use_proxy)
                    return
                except RangeNotSupported as exc:
                    if log:
                        log(f"镜像不支持按需 Range，回退整包：{exc}")
                except Exception as exc:
                    if log:
                        log(f"按需下载失败，回退整包：{exc}")

                def cb(done, total):
                    pct = (done * 80.0 / total) if total else 0.0
                    _write_progress(progress_file, pct, "下载 NVIDIA Streamline",
                                    recv=done, total=total)

                try:
                    _parallel_download(url, zip_path, progress_file, parts=4,
                                       use_proxy=use_proxy)
                except Exception as exc:
                    if log:
                        log(f"分段下载失败，改单连接续传：{exc}")
                    vl.download(url, zip_path, vl.Http(use_proxy=use_proxy),
                                progress=cb, retries=3)
                if not zipfile.is_zipfile(zip_path):
                    raise RuntimeError("下载结果不是 zip（镜像错误页）")
                _extract(zip_path, target, progress_file)
                if not complete(target):
                    raise RuntimeError("安装后校验未通过")
                _write_manifest(target, url, "full", zip_path.stat().st_size,
                                zip_path.stat().st_size)
                _write_progress(progress_file, 100, "NVIDIA 组件安装完成")
                shutil.rmtree(cache, ignore_errors=True)
                return
            except Exception as exc:
                last = exc
                if log:
                    log(f"NVIDIA 下载源 {idx} "
                        f"{'（代理）' if use_proxy else '（直连）'}失败：{exc}")
    raise RuntimeError(f"所有下载源都失败：{last}")
