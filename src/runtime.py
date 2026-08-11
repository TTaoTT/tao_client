"""运行环境管理：检测/下载 Node；检测 JDK/Maven（便携目录 / 自定义路径 / 系统 PATH）。"""
import os
import shutil
import zipfile
import tempfile
import subprocess
import urllib.request
from pathlib import Path


# ---------- Node ----------
def node_exe(base_dir, cfg):
    return Path(base_dir) / cfg.node["localDir"] / "node.exe"


def is_node_installed(base_dir, cfg):
    return node_exe(base_dir, cfg).exists()


def download_node(base_dir, cfg, progress_cb=None):
    """下载便携版 Node（win-x64 zip）并解压到 runtime/node。返回 node.exe 路径。"""
    version = cfg.node["version"]
    mirror = cfg.node["downloadMirror"].rstrip("/")
    url = f"{mirror}/v{version}/node-v{version}-win-x64.zip"
    dest = Path(base_dir) / cfg.node["localDir"]
    dest.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.gettempdir()) / f"node-{version}.zip"

    def _reporter(block_num, block_size, total_size):
        if progress_cb and total_size:
            progress_cb(min(100, int(block_num * block_size * 100 / total_size)))

    urllib.request.urlretrieve(url, tmp, _reporter if progress_cb else None)
    with zipfile.ZipFile(tmp) as z:
        z.extractall(dest)
    inner = dest / f"node-v{version}-win-x64"
    if inner.exists():
        for item in inner.iterdir():
            tgt = dest / item.name
            if tgt.exists():
                if tgt.is_dir():
                    shutil.rmtree(tgt)
                else:
                    tgt.unlink()
            item.rename(tgt)
        inner.rmdir()
    if tmp.exists():
        tmp.unlink()
    exe = node_exe(base_dir, cfg)
    if not exe.exists():
        raise RuntimeError("Node 解压后未找到 node.exe，可能版本/镜像不正确")
    return exe


def node_bin_dir(base_dir, cfg):
    return str((Path(base_dir) / cfg.node["localDir"]).resolve())


def node_exe_path(base_dir, cfg):
    """返回可用的 node 可执行文件路径（便携优先，否则系统 PATH）。"""
    if is_node_installed(base_dir, cfg):
        return str(node_exe(base_dir, cfg))
    return shutil.which("node") or ""


# ---------- JDK ----------
def jdk_home(base_dir, cfg):
    local = Path(base_dir) / cfg.jdk["localDir"]
    if (local / "bin" / "java.exe").exists() or (local / "bin" / "java").exists():
        return local
    return None


def is_jdk_installed(base_dir, cfg):
    return bool(jdk_home(base_dir, cfg)) or shutil.which("java") is not None


def java_bin_dir(base_dir, cfg):
    h = jdk_home(base_dir, cfg)
    return str(h / "bin") if h else ""


def java_exe_path(base_dir, cfg):
    """返回可用的 java 可执行文件路径（便携优先，否则系统 PATH）。"""
    h = jdk_home(base_dir, cfg)
    if h:
        name = "java.exe" if os.name == "nt" else "java"
        return str(h / "bin" / name)
    return shutil.which("java") or ""


# ---------- Maven ----------
def maven_home(base_dir, cfg):
    """Maven 主目录：自定义路径 > 便携 localDir > 系统 PATH。"""
    path = cfg.maven.get("path", "")
    if path:
        p = Path(path)
        if not p.is_absolute():
            p = Path(base_dir) / path
        # 允许直接填 bin/mvn 或 bin 或 maven 主目录
        if p.name in ("mvn.cmd", "mvn"):
            cand = p.parent.parent
        elif p.name == "bin":
            cand = p.parent
        else:
            cand = p
        if (cand / "bin" / "mvn.cmd").exists() or (cand / "bin" / "mvn").exists():
            return cand
    local = Path(base_dir) / cfg.maven["localDir"]
    if (local / "bin" / "mvn.cmd").exists() or (local / "bin" / "mvn").exists():
        return local
    return None


def is_maven_installed(base_dir, cfg):
    return bool(maven_home(base_dir, cfg)) or shutil.which("mvn") is not None


def maven_bin_dir(base_dir, cfg):
    h = maven_home(base_dir, cfg)
    return str(h / "bin") if h else ""


def maven_exe_path(base_dir, cfg):
    """返回可用的 mvn 可执行文件路径（便携优先，否则系统 PATH）。"""
    h = maven_home(base_dir, cfg)
    if h:
        name = "mvn.cmd" if os.name == "nt" else "mvn"
        return str(h / "bin" / name)
    return shutil.which("mvn") or ""


# ---------- 版本检测 ----------
def _run_first_line(cmd, timeout=20):
    try:
        kw = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kw["startupinfo"] = si
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
        out = (p.stdout or "") + (p.stderr or "")
        for line in out.splitlines():
            line = line.strip()
            if line:
                return line
    except Exception:  # noqa: BLE001
        return None
    return None


def detect_node_version(base_dir, cfg):
    exe = node_exe_path(base_dir, cfg)
    if not exe:
        return None
    return _run_first_line([exe, "--version"])


def detect_java_version(base_dir, cfg):
    exe = java_exe_path(base_dir, cfg)
    if not exe:
        return None
    return _run_first_line([exe, "-version"])


def detect_maven_version(base_dir, cfg):
    exe = maven_exe_path(base_dir, cfg)
    if not exe:
        return None
    return _run_first_line([exe, "-v"])


def build_tool_env(base_dir, cfg):
    """拼出包含 Node/Java/Maven 的 PATH，并设置 JAVA_HOME，供子进程使用。"""
    env = os.environ.copy()
    prefix = []
    if is_node_installed(base_dir, cfg):
        prefix.append(node_bin_dir(base_dir, cfg))
    jb = java_bin_dir(base_dir, cfg)
    if jb:
        prefix.append(jb)
        jh = jdk_home(base_dir, cfg)
        if jh:
            env["JAVA_HOME"] = str(Path(jh).resolve())
    mb = maven_bin_dir(base_dir, cfg)
    if mb:
        prefix.append(mb)
    if prefix:
        env["PATH"] = os.pathsep.join(prefix) + os.pathsep + env.get("PATH", "")
    return env
