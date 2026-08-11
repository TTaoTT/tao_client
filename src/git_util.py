"""Git 命令封装：克隆/拉取/状态/提交推送/日志。统一走 subprocess，错误抛 GitError。"""
import os
import subprocess
import sys
from pathlib import Path


class GitError(Exception):
    pass


def _hidden_startup():
    """Windows 下返回隐藏窗口的 STARTUPINFO，避免每次 git 调用弹黑窗。"""
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return si


def _decode(raw):
    """git 输出在 Windows 默认是 GBK；优先按 utf-8 解，失败回退 gbk，避免中文乱码。"""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", "replace")


def _run(args, cwd=None, timeout=600):
    try:
        kw = {}
        if os.name == "nt":
            kw["startupinfo"] = _hidden_startup()
        res = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            **kw,
        )
    except subprocess.TimeoutExpired as e:
        raise GitError(f"git 超时: {e}") from e
    except FileNotFoundError as e:
        raise GitError("git 未安装或不在 PATH 中") from e
    out = _decode(res.stdout)
    if res.returncode != 0:
        msg = (_decode(res.stderr) or out or "git 执行失败").strip()
        raise GitError(msg)
    return out.strip()


def clone(url, dest, branch=None):
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise GitError(f"目标目录非空: {dest}")
    args = ["clone", url, str(dest)]
    if branch:
        args += ["-b", branch]
    return _run(args)


def pull(cwd, remote="origin", branch=None):
    args = ["pull", remote]
    if branch:
        args.append(branch)
    return _run(args, cwd=cwd)


def fetch(cwd, remote="origin"):
    return _run(["fetch", remote], cwd=cwd)


def ahead_behind(cwd, remote="origin", branch=None):
    """返回 (落后提交数, 领先提交数)：
    落后 = 远端有而本地没有的提交（可 pull 更新）；
    领先 = 本地有而远端没有的提交（未推送）。"""
    if not branch:
        branch = current_branch(cwd)
    if not branch:
        return 0, 0
    try:
        out = _run(["rev-list", "--left-right", "--count", f"{remote}/{branch}...HEAD"], cwd=cwd)
        left, right = out.split()
        return int(left), int(right)
    except GitError:
        return 0, 0


def add_commit_push(cwd, message, remote="origin", branch=None):
    _run(["add", "-A"], cwd=cwd)
    if not status_short(cwd).strip():
        raise GitError("没有可提交的改动")
    _run(["commit", "-m", message], cwd=cwd)
    if not branch:
        branch = current_branch(cwd)
    _run(["push", remote, branch], cwd=cwd)


def add_commit_push_exclude(cwd, message, excludes, remote="origin", branch=None):
    """提交并推送，但通过 pathspec :(exclude) 排除指定路径（如模块目录）。

    excludes 为相对 cwd 的路径列表；被排除的目录改动不会进入提交。
    """
    args = ["add", "-A", "--", "."]
    for ex in excludes:
        args.append(f":(exclude){ex}")
    _run(args, cwd=cwd)
    if not status_short(cwd).strip():
        raise GitError("没有可提交的改动（或改动均在被排除的路径内）")
    _run(["commit", "-m", message], cwd=cwd)
    if not branch:
        branch = current_branch(cwd)
    _run(["push", remote, branch], cwd=cwd)


def status_short(cwd):
    return _run(["status", "--porcelain"], cwd=cwd)


def dirty(cwd):
    return bool(status_short(cwd).strip())


def current_branch(cwd):
    return _run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)


def remote_url(cwd, remote="origin"):
    try:
        return _run(["remote", "get-url", remote], cwd=cwd).strip()
    except GitError:
        return ""


def info(cwd):
    """读取目录的 Git 信息并返回 dict：branch / remote / last / dirty。

    供客户端「自动读取 Git 信息」使用：从已配置的前端/后端目录（或模块目录）
    直接读取远程地址、当前分支、最近一次提交与是否有未提交改动。
    """
    branch = ""
    remote = ""
    last = ""
    d = None
    try:
        branch = current_branch(cwd) or ""
    except GitError:
        branch = ""
    try:
        remote = remote_url(cwd) or ""
    except GitError:
        remote = ""
    try:
        logs = log(cwd, 1)
        last = logs[0] if logs else ""
    except GitError:
        last = ""
    try:
        d = dirty(cwd)
    except GitError:
        d = None
    return {"branch": branch or "", "remote": remote or "", "last": last or "", "dirty": d}


def add_commit_push(cwd, message, remote="origin", branch=None):
    _run(["add", "-A"], cwd=cwd)
    if not status_short(cwd).strip():
        raise GitError("没有可提交的改动")
    _run(["commit", "-m", message], cwd=cwd)
    if not branch:
        branch = current_branch(cwd)
    _run(["push", remote, branch], cwd=cwd)


def log(cwd, n=10):
    """返回提交记录列表：['a1b2c3 信息 (作者, 相对时间)', ...]"""
    out = _run(["log", f"--max-count={n}", "--pretty=format:%h %s (%an, %ar)"], cwd=cwd)
    return [l for l in out.splitlines() if l.strip()]


def open_dir(path):
    """用系统文件管理器打开目录（Windows 用 explorer）。"""
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", str(path)])
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
