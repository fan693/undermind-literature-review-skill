"""Opt-in smoke test of Codex's actual local marketplace cache, without user settings."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from distribution import install
from releases import MARKETPLACE, NAME, directory, verify_marketplace


def check(codex, archive, home):
    config = home / ".codex"
    config.mkdir()
    env = dict(HOME=str(home), CODEX_HOME=str(config), PATH=os.environ["PATH"],
               XDG_CACHE_HOME=str(home / ".cache"), XDG_CONFIG_HOME=str(home / ".config"),
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")

    def run(*args, check=True):
        return subprocess.run([codex, *args], env=env, cwd=home, check=check, timeout=60,
                              text=True, capture_output=True)

    if (ROOT / MARKETPLACE).exists():
        raise ValueError("源码目录存在可注册的市场清单")
    # Only the fixture is offered to the host, never the developer checkout.
    source = home / "development fixture"
    (source / ".codex-plugin").mkdir(parents=True)
    for name in ("plugin.json", "marketplace.template.json"):
        shutil.copyfile(ROOT / ".codex-plugin" / name, source / ".codex-plugin" / name)
    for name in (".env", ".git/HEAD", "Research/state.json", "Papers/example.pdf",
                 ".venv/example", "node_modules/example"):
        marker = source / name
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("synthetic")
    if run("plugin", "marketplace", "add", source, check=False).returncode == 0:
        raise ValueError("宿主接受了未经打包的开发目录")

    target = home / "clean distribution" / NAME
    target.parent.mkdir()
    install(archive, target, apply=True)
    release = verify_marketplace(target)
    expected = directory(target, marketplace=True)
    run("plugin", "marketplace", "add", target)
    info = json.loads(run("plugin", "add", NAME + "@literature-review", "--json").stdout)
    cache = Path(info["installedPath"]).resolve()
    if not cache.is_relative_to(config) or verify_marketplace(cache) != release:
        raise ValueError("插件缓存位置或版本不符")
    if directory(cache, marketplace=True) != expected:
        raise ValueError("插件缓存与原始分发文件不一致")
    return dict(codex=run("--version").stdout.strip(), release=release, cache_files=len(expected),
                source_rejected=True, cache_matches=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--codex", default="codex")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(check(args.codex, args.archive, Path(tmp).resolve()), indent=2))
