"""后端启动结构扫描：找出所有可运行的 Spring Boot 启动类与 application 配置文件。

用于客户端「选择启动哪个后端项目 + 读取哪个配置文件」。
「可运行」判定：类带启动注解（@SpringBootApplication / @SpringBootConfiguration /
@EnableAutoConfiguration），且含 public static void main(String[] args) 方法，
并排除 src/test 下的测试类。
"""
import os
import re
from pathlib import Path

_PKG_RE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
_CFG_RE = re.compile(r"^application([\w.-]*)\.(yml|yaml|properties)$")
_BOOT_RE = re.compile(
    r"@SpringBootApplication|@SpringBootConfiguration|@EnableAutoConfiguration"
)
_MAIN_RE = re.compile(
    r"public\s+static\s+void\s+main\s*\(\s*(?:String|java\.lang\.String)\s*\[\]\s*\w*\s*\)"
)


def scan_module_jars(module_dir):
    """扫描某 Maven 子模块 target/ 下已打包的 jar 文件（「选择启动哪个包」用）。

    返回 [{"name": "epf-admin-0.0.1-SNAPSHOT-execute.jar", "path": "...", "executable": True}]
    - 可执行优先：Spring Boot 的 *-execute.jar（直接 java -jar 跑主类）排最前；
    - 过滤 *-sources.jar / *-javadoc.jar（非可运行产物）；
    - 模块未打包（target 不存在或为空）时返回空列表，UI 提示先「打包(package)」。
    """
    module_dir = Path(module_dir)
    target = module_dir / "target"
    out = []
    if target.exists():
        for f in sorted(target.glob("*.jar")):
            if f.name.endswith(("-sources.jar", "-javadoc.jar")):
                continue
            out.append({
                "name": f.name,
                "path": str(f),
                "executable": "-execute" in f.name,
            })
    out.sort(key=lambda j: (not j["executable"], j["name"]))
    return out


def scan_boot_apps(be_dir):
    """扫描后端项目所有「可运行的 Spring Boot 启动类」。

    返回 [{"module": "epf-admin", "mainClass": "com.epf.AdminApplication",
           "file": "...", "runnable": True}]
    - runnable：带启动注解且含 main 方法（可 spring-boot:run / java -jar 启动）；
    - module 由相对路径推断（be_dir/<module>/src/main/java/...），epf-admin 排最前；
    - 跳过 src/test 下的类与 target 产物。
    """
    be_dir = Path(be_dir)
    apps = []
    if not be_dir.exists():
        return apps
    for root, dirs, files in os.walk(be_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "target", "node_modules", "dist")]
        root_norm = str(root).replace("\\", "/")
        if "/src/test/" in root_norm:
            continue  # 跳过测试目录
        for f in files:
            if not f.endswith(".java"):
                continue
            p = Path(root) / f
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if not _BOOT_RE.search(text):
                continue
            m = _PKG_RE.search(text)
            pkg = m.group(1) if m else ""
            cls = f[:-5]
            rel = p.relative_to(be_dir)
            parts = rel.parts
            module = ""
            for i, part in enumerate(parts):
                if part == "src" and i >= 1:
                    module = parts[i - 1]
                    break
            apps.append({
                "module": module or "",
                "mainClass": (pkg + "." + cls) if pkg else cls,
                "file": str(p),
                "runnable": bool(_MAIN_RE.search(text)),
            })
    apps.sort(key=lambda a: (0 if a["module"] == "epf-admin" else 1,
                             not a["runnable"], a["module"]))
    return apps


def scan_profiles(module_dir):
    """扫描某子模块 src/main/resources 下的 application 配置文件。

    返回 [{"name": "default", "file": "application.yml"}, {"name": "dev", "file": "application-dev.yml"}]
    name 为 profile 名（application-dev.yml -> dev）；无配置时给一个 default 兜底。
    """
    res = Path(module_dir) / "src" / "main" / "resources"
    out = []
    if res.exists():
        for f in sorted(res.iterdir()):
            if not f.is_file():
                continue
            mt = _CFG_RE.match(f.name)
            if mt:
                name = (mt.group(1) or "").lstrip("-") or "default"
                out.append({"name": name, "file": f.name})
    if not out:
        out = [{"name": "default", "file": "application.yml"}]
    return out


def scan_fe_envs(fe_dir):
    """扫描前端项目 .env* 文件 -> 环境(mode)名列表（Node 评估用：vite --mode 等价 Spring profile）。

    跳过 .env.example（模板）与 .env.local（本机私密，一般不切换）。
    """
    fe_dir = Path(fe_dir)
    envs = []
    if fe_dir.exists():
        for f in sorted(fe_dir.iterdir()):
            if not f.is_file():
                continue
            if f.name == ".env.example" or f.name.endswith(".local"):
                continue
            if re.fullmatch(r"\.env(\.\w+)?", f.name):
                mode = (f.name.split(".", 1)[1] if "." in f.name else "") or "default"
                envs.append({"mode": mode, "file": f.name})
    if not envs:
        envs = [{"mode": "default", "file": ".env"}]
    return envs
