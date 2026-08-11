"""后端健康自检：在客户端「后端启动」前后拦截三类常见问题。

1) 毒类扫描（poison class）：Maven 构建"带错放行"时，class 文件会残留
   "Unresolved compilation problem" 字符串；此类接口运行时一调用就抛异常(500)。
   扫描 .m2 里 epf 依赖模块的 jar，检出即提示修复源码后重新 install。
2) 源码时效对比：模块源码最新 .java 比 .m2 jar 新 → 提示先「安装(install)」再启动，
   否则 spring-boot:run 从 .m2 拿旧 jar（"重启没更新"的常见根因）。
3) 端口就绪探测：后端启动后轮询 HTTP 端口，确认真正起来并给出明确反馈。
"""
import os
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

POISON_MARK = b"Unresolved compilation problem"

# epf-project 依赖/常改的后端模块（按 .m2 中的 groupId com.epf 查找）
BACKEND_MODULES = ["epf-framework", "epf-admin", "epf-manager", "epf-flowable", "epf-form", "epf-project"]


def m2_repo(cfg):
    """本地 Maven 仓库：优先 ~/.m2/repository（settings.xml 未单独配置时的默认）。"""
    home = Path.home() / ".m2" / "repository"
    if home.exists():
        return home
    up = os.environ.get("USERPROFILE") or os.environ.get("HOME") or "C:/Users/Public"
    return Path(up) / ".m2" / "repository"


def _find_jars(m2, module, skip_execute=False):
    """找 module 的 .m2 产物 jar（排除 sources/javadoc；skip_execute 时跳过 -execute 肥包）。"""
    d = m2 / "com" / "epf" / module
    if not d.exists():
        return []
    out = []
    for v in sorted(d.iterdir(), key=lambda p: p.name):
        if not v.is_dir():
            continue
        for f in v.glob(f"{module}-*.jar"):
            name = f.name
            if "sources" in name or "javadoc" in name:
                continue
            if skip_execute and "-execute" in name:
                continue
            out.append(f)
    return out


def _poison_count(jar):
    """统计单个 jar 中残留编译错误字符串的 class 数量。"""
    n = 0
    try:
        with zipfile.ZipFile(jar) as z:
            for info in z.infolist():
                if not info.filename.endswith(".class"):
                    continue
                try:
                    if POISON_MARK in z.read(info):
                        n += 1
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        return 0
    return n


def scan_poison(cfg, base, include_execute=False):
    """扫描依赖模块 .m2 jar。返回 [{module, jar, count}]；空列表 = 全部干净。

    include_execute=False（默认）：只扫普通 jar，速度快，用于启动前快速检查；
    include_execute=True：连 -execute 肥包一起扫，用于「自检」按钮/install 后复核。
    """
    m2 = m2_repo(cfg)
    result = []
    for mod in BACKEND_MODULES:
        for jar in _find_jars(m2, mod, skip_execute=not include_execute):
            n = _poison_count(jar)
            if n:
                result.append({"module": mod, "jar": str(jar), "count": n})
    return result


def _newest_java(module_dir):
    """模块 src 下最新 .java 的 mtime（跳过 target 构建产物）。"""
    root = Path(module_dir)
    if not root.exists():
        return None
    latest = 0.0
    for dp, dirs, fns in os.walk(root):
        if "target" in dp.split(os.sep) or dp.endswith("target"):
            continue
        for fn in fns:
            if fn.endswith(".java"):
                try:
                    latest = max(latest, os.path.getmtime(os.path.join(dp, fn)))
                except OSError:
                    pass
    return latest or None


def check_staleness(cfg, base):
    """源码比 .m2 jar 新的模块列表 [{module}]。空列表 = 全部已安装（或无从对比）。"""
    m2 = m2_repo(cfg)
    be_dir = Path(cfg.be_dir(base))
    out = []
    for mod in BACKEND_MODULES:
        jars = _find_jars(m2, mod)
        if not jars:
            continue
        jar_mtime = max(os.path.getmtime(str(j)) for j in jars)
        src = _newest_java(be_dir / mod)
        if src and src > jar_mtime + 1.0:  # 1s 容差，避免时钟抖动
            out.append({"module": mod, "src": src, "jar": jar_mtime})
    return out


def probe_http(host, port, path="/epf-admin/", timeout=3.0):
    """HTTP 可达即 True（任意状态码，包括 401/404 —— 只要服务活着）。"""
    try:
        req = urllib.request.Request(f"http://{host}:{port}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:  # noqa: BLE001
        return False


def be_port(cfg):
    return int(getattr(cfg, "bePort", 8085) or 8085)


def wait_backend(cfg, timeout=150.0, interval=2.0):
    """轮询后端端口直到就绪；超时返回 False。"""
    port = be_port(cfg)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if probe_http("127.0.0.1", port):
            return True
        time.sleep(interval)
    return probe_http("127.0.0.1", port)
