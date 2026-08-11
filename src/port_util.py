"""端口工具：探测端口占用、按端口查找并结束进程（Windows 优先）。

用途（EPF 客户端「运行状态以端口为准」）：
- port_in_use()     ：socket 探测，判断端口是否正在被监听（比进程线程状态更真实）
- find_pid_on_port(): netstat -ano 找出监听该端口的 PID
- proc_name()       ：取进程名（tasklist）
- proc_cmdline()    ：取进程命令行（wmic 优先，回退 PowerShell）
- kill_port()       ：按端口结束占用进程，带进程名/命令行校验，防误杀无关程序
- ensure_port_free(): 循环等待端口释放（stop 流程用）
"""
import os
import re
import socket
import subprocess
import time


def _proc_kw():
    """Windows 下隐藏子进程窗口的 kwargs（双保险：CREATE_NO_WINDOW + SW_HIDE），
    避免 netstat/tasklist/taskkill 每次调用弹黑色 DOS 窗。"""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kw["startupinfo"] = si
    return kw


def port_in_use(port, host="127.0.0.1", timeout=0.5):
    """探测端口是否被监听：TCP 连接成功即视为占用。"""
    if not port:
        return False
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, int(port))) == 0
    except OSError:
        return False
    finally:
        s.close()


def find_pid_on_port(port):
    """netstat -ano 查找监听指定端口的 PID（取第一个匹配，含 IPv4/IPv6）。"""
    if not port:
        return None
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            timeout=8, errors="replace", **_proc_kw(),
        ).stdout
    except Exception:  # noqa: BLE001
        return None
    pat = re.compile(r":%d(?!\d)\s+.*?LISTENING\s+(\d+)" % int(port))
    for line in out.splitlines():
        if "LISTENING" not in line:
            continue
        m = pat.search(line)
        if m:
            return m.group(1)
    return None


def proc_name(pid):
    """取进程名（如 node.exe / java.exe），失败返回空串。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq %s" % pid, "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=8, errors="replace", **_proc_kw(),
        ).stdout
        line = (out or "").strip().splitlines()
        if line:
            # CSV 形如: "node.exe","1234","Console","1","  12,345 K"
            return line[0].split('","')[0].strip('"')
    except Exception:  # noqa: BLE001
        pass
    return ""


def proc_cmdline(pid):
    """取进程命令行；wmic 在新系统已弃用，依次尝试 PowerShell 回退。"""
    for cmd in (
        ["wmic", "process", "where", "ProcessId=%s" % pid, "get", "CommandLine", "/value"],
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_Process -Filter 'ProcessId=%s').CommandLine" % pid],
    ):
        try:
            out = subprocess.run(
                cmd, capture_output=True, text=True, timeout=8, errors="replace",
                **_proc_kw(),
            )
            text = ((out.stdout or "") + (out.stderr or "")).strip()
            m = re.search(r"CommandLine=(.*)", text, re.S)
            if m:
                return m.group(1).strip()
            if text and "CommandLine" not in text and "CIM" not in text:
                return text
        except Exception:  # noqa: BLE001
            continue
    return ""


def kill_port(port, hint="", skip_check=False):
    """按端口结束占用进程（一次尝试，不循环等待）。

    hint: 项目关键字（如 epf-admin-web / epf-cloud2）。校验规则：
          - hint 非空：进程命令行须包含 hint（命中本项目才杀，防误杀无关程序）；
          - hint 为空：仅允许 node.exe / java.exe。
    skip_check: True 时跳过校验直接杀（调用方已确认归属时用）。
    返回 True 表示已发起结束；False 表示未匹配/无需处理。
    """
    if not port or not port_in_use(port):
        return False
    pid = find_pid_on_port(port)
    if not pid:
        return False
    if not skip_check:
        name = (proc_name(pid) or "").lower()
        cl = proc_cmdline(pid) or ""
        if hint:
            if not (hint in cl or hint in name):
                return False
        elif name not in ("node.exe", "java.exe"):
            return False
    subprocess.run(["taskkill", "/PID", pid, "/T", "/F"],
                   capture_output=True, timeout=8, **_proc_kw())
    return True


def ensure_port_free(port, hint="", wait=5.0):
    """循环等待端口释放：期间若仍占用则按端口强杀（带校验）。

    返回 True 表示端口已释放；False 表示等待超时仍未释放。
    """
    if not port:
        return True
    deadline = time.time() + wait
    while time.time() < deadline:
        if not port_in_use(port):
            return True
        kill_port(port, hint=hint)
        time.sleep(0.4)
    return not port_in_use(port)
