# coding: utf8
"""V1.9.13 在线组件下载器（无第三方依赖）。

只做三件事：按备用线路顺序下载、边下边报进度、下载完做大小/SHA256 校验。
UI 传进度回调即可画进度条；出错自动换下一条线路，最后才抛错。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
import urllib.parse
import urllib.request
from pathlib import Path

from version import APP_VERSION


class DownloadError(RuntimeError):
    pass


def human_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024.0
    return "0 B"


def sha256_file(path, cancel=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise DownloadError("用户取消")
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def candidate_urls(rel: str, bases) -> list:
    """把相对路径拼到多个基址上；同一 URL 只留一次。"""
    rel = str(rel or "").replace("\\", "/").lstrip("/")
    out = []
    for base in bases or []:
        base = str(base or "").strip()
        if not base:
            continue
        if "{rel}" in base:
            u = base.replace("{rel}", rel)
        else:
            u = base.rstrip("/") + "/" + rel
        if u not in out:
            out.append(u)
    return out


def _proxy_is_configured() -> bool:
    try:
        return bool(urllib.request.getproxies())
    except Exception:
        return False


def _open(url, timeout, headers=None, use_proxy: bool = True):
    """打开下载连接。

    组件 CDN 默认走系统代理（很多用户只有代理能连 GitHub/镜像）；
    代理配置坏掉时 _open_auto 会自动改直连，不会一条路走到黑。
    """
    h = {"User-Agent": f"VictoryLauncher/{APP_VERSION} (+win)",
         "Accept-Encoding": "identity", "Connection": "close"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    if use_proxy:
        return urllib.request.urlopen(req, timeout=timeout)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _open_auto(url, timeout, headers=None):
    try:
        return _open(url, timeout, headers=headers, use_proxy=True)
    except Exception:
        # 没有配置代理时没必要再试直连（本来就是直连）；配置了代理才回退。
        if not _proxy_is_configured():
            raise
        return _open(url, timeout, headers=headers, use_proxy=False)


def _range_total(header: str) -> int:
    try:
        return int(str(header or "").rsplit("/", 1)[-1])
    except Exception:
        return 0


def download_file(urls, dest, progress=None, retries: int = 2,
                  timeout: float = 30.0, expected_size: int = 0,
                  sha256: str = "", cancel=None, chunk: int = 1024 * 1024,
                  low_speed_seconds: float = 20.0,
                  min_speed: float = 48 * 1024) -> dict:
    """下载到 dest.part，校验后原子替换 dest。

    同一线路重试时保留 .part 并用 HTTP Range 续传；代理失败自动
    回退直连；大文件持续低于 min_speed 时提前换下一条线路（不再“越下越慢”）。

    返回 {ok, path, url, bytes, sha256, attempts}；全部失败抛 DownloadError。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    urls = [u for u in (urls or []) if str(u or "").strip()]
    if not urls:
        raise DownloadError("没有可用的下载线路")
    last_err = ""
    attempts = 0

    def _finish() -> dict:
        size = part.stat().st_size
        if expected_size and size != int(expected_size):
            raise DownloadError(f"大小不符：{size} != {expected_size}")
        got_sha = ""
        if sha256:
            _report(progress, size, size, time.time(), "", 0, "校验", base=size)
            got_sha = sha256_file(part, cancel=cancel)
            if got_sha != str(sha256).lower():
                raise DownloadError(f"SHA256 不符：{got_sha[:12]}…")
        try:
            if dest.exists():
                dest.unlink()
            os.replace(part, dest)
        except Exception:
            shutil.move(str(part), str(dest))
        return {"ok": True, "path": str(dest), "url": "", "bytes": size,
                "sha256": got_sha, "attempts": attempts}

    for url_index, url in enumerate(urls):
        for attempt in range(max(1, int(retries))):
            if cancel is not None and cancel.is_set():
                raise DownloadError("用户取消")
            attempts += 1
            try:
                have = part.stat().st_size if part.exists() else 0
                if expected_size:
                    if have > int(expected_size):
                        part.unlink(missing_ok=True)
                        have = 0
                    elif have == int(expected_size):
                        # 上次已经下满，只差校验/改名，不再重新拉 263 MB。
                        try:
                            return {**_finish(), "url": url}
                        except Exception:
                            part.unlink(missing_ok=True)
                            have = 0
                if url.startswith("file://"):
                    p = urllib.parse.unquote(url[7:])
                    if p.startswith("/") and len(p) > 2 and p[2] == ":":
                        p = p[1:]          # file:///C:/... -> C:/...
                    src = Path(p)
                    total = src.stat().st_size
                    if have >= total:
                        have = 0
                    t0 = time.time()
                    with open(src, "rb") as f, open(part, "ab" if have else "wb") as out:
                        f.seek(have)
                        recv = have
                        while True:
                            if cancel is not None and cancel.is_set():
                                raise DownloadError("用户取消")
                            b = f.read(chunk)
                            if not b:
                                break
                            out.write(b)
                            recv += len(b)
                            _report(progress, recv, total, t0, url, attempt, "下载",
                                    base=have)
                else:
                    hdr = {}
                    if have > 0:
                        hdr["Range"] = f"bytes={have}-"
                    resp = _open_auto(url, timeout, headers=hdr)
                    status = int(getattr(resp, "status", 200) or 200)
                    if status == 416:
                        try:
                            resp.close()
                        except Exception:
                            pass
                        part.unlink(missing_ok=True)
                        raise DownloadError("断点位置无效，已从头重下")
                    if have and status == 206:
                        total = _range_total(resp.headers.get("Content-Range")) \
                            or int(expected_size or 0) \
                            or (have + int(resp.headers.get("Content-Length") or 0))
                        mode = "ab"
                    else:
                        # 下载源不支持 Range（200）：丢掉旧断点从头来，避免拼坏。
                        have = 0
                        total = int(resp.headers.get("Content-Length") or expected_size or 0)
                        mode = "wb"
                    t0 = time.time()
                    recv = have
                    with resp, open(part, mode) as out:
                        while True:
                            if cancel is not None and cancel.is_set():
                                raise DownloadError("用户取消")
                            b = resp.read(chunk)
                            if not b:
                                break
                            out.write(b)
                            recv += len(b)
                            _report(progress, recv, total, t0, url, attempt, "下载",
                                    base=have)
                            elapsed = time.time() - t0
                            got = recv - have
                            # 只对大文件、且还有别的线路/重试机会时启用；20 秒
                            # 采样避免刚连上时的 TCP 慢启动被误判。
                            can_switch = (url_index + 1 < len(urls)
                                          or attempt + 1 < max(1, int(retries)))
                            if (can_switch and total >= 8 << 20
                                    and elapsed >= low_speed_seconds and got > 0
                                    and got / elapsed < min_speed):
                                raise DownloadError(
                                    f"速度过低（{got / elapsed / 1024:.0f} KB/s），切换线路")
                    if total and part.stat().st_size < total:
                        raise DownloadError(
                            f"连接提前结束：{part.stat().st_size}/{total} 字节")
                return {**_finish(), "url": url}
            except DownloadError as e:
                last_err = f"{url}：{e}"
                msg = str(e)
                # 大小/SHA 不符说明 .part 已坏；网络中断/限速则保留断点续传。
                if ("大小不符" in msg or "SHA256" in msg
                        or "断点位置无效" in msg or "不是 zip" in msg):
                    try:
                        part.unlink(missing_ok=True)
                    except Exception:
                        pass
                if attempt + 1 < max(1, int(retries)):
                    time.sleep(min(3.0, 0.6 * (attempt + 1)))
            except Exception as e:
                last_err = f"{url}：{e}"
                # 网络异常保留 .part，下一条线路/下一次重试从断点继续。
                if attempt + 1 < max(1, int(retries)):
                    time.sleep(min(3.0, 0.6 * (attempt + 1)))
    raise DownloadError("所有下载线路都失败：" + last_err)


def _report(cb, recv, total, t0, url, attempt, stage, base: int = 0):
    if cb is None:
        return
    dt = max(0.05, time.time() - t0)
    got = max(0, int(recv or 0) - int(base or 0))
    try:
        cb({"pct": (100.0 * recv / total) if total else 0.0,
            "recv": recv, "total": total, "speed": got / dt,
            "stage": stage, "url": url, "attempt": attempt})
    except Exception:
        pass


def download_with_fallback(manifest: dict, component_id: str, root,
                           bases, progress=None, retries: int = 2,
                           timeout: float = 30.0, cancel=None) -> dict:
    """按 payload_manifest.json 的组件条目下载。"""
    comps = (manifest or {}).get("components") or []
    item = next((c for c in comps if str(c.get("id")) == str(component_id)), None)
    if not item:
        raise DownloadError(f"清单里没有组件：{component_id}")
    urls = list(item.get("urls") or [])
    urls += candidate_urls(str(item.get("file") or ""), bases)
    dest = Path(root) / str(item.get("dest") or item.get("file") or component_id)
    return download_file(urls, dest, progress=progress, retries=retries,
                         timeout=timeout, expected_size=int(item.get("size") or 0),
                         sha256=str(item.get("sha256") or ""), cancel=cancel)
