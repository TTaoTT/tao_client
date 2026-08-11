"""模块 -> 总体项目 同步（复制快照模式，忽略 .git）。前端/后端目标目录按模块类型区分。"""
import shutil
from pathlib import Path


def module_target(base, cfg, name):
    return cfg.sync_target(base, name)


def sync_module(base, cfg, name):
    src = cfg.module_dir_resolve(base, name)
    tgt = cfg.sync_target(base, name)
    if not src.exists():
        raise RuntimeError(f"模块不存在: {name}")
    if tgt.exists():
        shutil.rmtree(tgt)
    shutil.copytree(src, tgt, ignore=shutil.ignore_patterns(".git"))
    return tgt


def sync_all(base, cfg, names=None):
    names = names or [m["name"] for m in cfg.modules]
    synced = []
    for n in names:
        sync_module(base, cfg, n)
        synced.append(n)
    return synced
