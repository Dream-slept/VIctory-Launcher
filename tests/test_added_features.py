from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_nvidia_downloader_has_domestic_mirrors_and_validation():
    text = (ROOT / "nvidia_sdk_install.py").read_text(
        encoding="utf-8", errors="ignore")
    for name in ("ghfast.top", "gh-proxy.com", "ghproxy.net",
                 "EXPECTED", "nvidia-sdk-manifest.json", "streamline-sdk-"):
        assert name in text
    block = text.split("DIRECT =", 1)[1].split("def _sdk_dir", 1)[0]
    assert block.index("gh-proxy.com") < block.index("ghfast.top") < block.rindex("DIRECT,")




