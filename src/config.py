"""客户端配置：加载/保存 client.json。支持前端/后端双主程序、Node/JDK/Maven 运行环境、模块清单。"""
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

DEFAULT_CONFIG = {
    "fe": {"gitUrl": "", "branch": "main", "localDir": "project/epf-admin-web", "dir": ""},
    "be": {"gitUrl": "", "branch": "main", "localDir": "project/epf-cloud2", "dir": ""},
    "node": {"version": "20.11.1", "downloadMirror": "https://nodejs.org/dist", "localDir": "runtime/node"},
    "jdk": {"version": "17.0.10", "downloadMirror": "", "localDir": "runtime/jdk"},
    "maven": {"version": "3.9.6", "downloadMirror": "", "localDir": "runtime/maven", "path": ""},
    "modules": [],
    "modulesDir": "modules",
    "modulesDirFe": "modules/fe",
    "modulesDirBe": "modules/be",
    "syncTargetFe": "project/epf-admin-web/src/modules",
    "syncTargetBe": "project/epf-cloud2/epf-admin/modules",
    "manifest": "modules.manifest.json",
    "autoSync": True,
    "beStartModule": "",
    "beProfile": "",
    "beStartMode": "mvn",
    "beJarPath": "",
    "feCommitExclude": "",
    "beCommitExclude": "",
    "fePort": 1010,
    "bePort": 8085,
}


@dataclass
class AppConfig:
    fe: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["fe"]))
    be: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["be"]))
    node: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["node"]))
    jdk: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["jdk"]))
    maven: dict = field(default_factory=lambda: dict(DEFAULT_CONFIG["maven"]))
    modules: list = field(default_factory=list)
    modulesDir: str = "modules"
    modulesDirFe: str = "modules/fe"
    modulesDirBe: str = "modules/be"
    syncTargetFe: str = "project/epf-admin-web/src/modules"
    syncTargetBe: str = "project/epf-cloud2/epf-admin/modules"
    manifest: str = "modules.manifest.json"
    autoSync: bool = True
    beStartModule: str = ""
    beProfile: str = ""
    beStartMode: str = "mvn"
    beJarPath: str = ""
    feCommitExclude: str = ""
    beCommitExclude: str = ""
    fePort: int = 1010
    bePort: int = 8085

    @classmethod
    def load(cls, path):
        p = Path(path)
        if not p.exists():
            return cls()
        data = json.loads(p.read_text(encoding="utf-8"))
        cfg = cls()
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    def save(self, path):
        Path(path).write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---- 路径辅助 ----
    @staticmethod
    def _abs(base, p):
        p = Path(p)
        return p if p.is_absolute() else Path(base) / p

    def fe_dir(self, base):
        d = self.fe.get("dir") or self.fe.get("localDir") or "project/epf-admin-web"
        return self._abs(base, d)

    def be_dir(self, base):
        d = self.be.get("dir") or self.be.get("localDir") or "project/epf-cloud2"
        return self._abs(base, d)

    def module_record(self, name):
        for m in self.modules:
            if m["name"] == name:
                return m
        return None

    def module_type(self, name):
        r = self.module_record(name)
        return r["type"] if r else None

    def module_dir(self, base, name):
        # 按模块类型存到各自配置的前端/后端「模块存放位置」（无前缀，纯模块名）。
        mtype = self.module_type(name) or "fe"
        sub = self.modulesDirFe if mtype == "fe" else self.modulesDirBe
        return Path(base) / sub / name

    def module_dir_resolve(self, base, name):
        """返回模块实际目录。

        本地导入模块（local=True 且有 srcPath）：直接返回其原始文件夹，同步/打开/删除都作用于该文件夹；
        其余（Git 模块 / 历史模块）按类型目录逐级回退：
        <类型目录>/<name> -> 旧全局 modulesDir/<name> -> 旧前缀 modulesDir/fe-<name>。
        """
        r = self.module_record(name)
        if r and r.get("local"):
            sp = r.get("srcPath") or ""
            if sp:
                p = Path(sp)
                return p if p.is_absolute() else Path(base) / sp
        return self._legacy_module_dir(base, name, r)

    def _legacy_module_dir(self, base, name, r=None):
        mtype = (r.get("type") if r else None) or self.module_type(name) or "fe"
        sub = self.modulesDirFe if mtype == "fe" else self.modulesDirBe
        p = Path(base) / sub / name
        if p.exists():
            return p
        g = Path(base) / self.modulesDir / name
        if g.exists():
            return g
        prefix = "fe-" if mtype == "fe" else "be-"
        alt = Path(base) / self.modulesDir / (prefix + name)
        if alt.exists():
            return alt
        return p

    def sync_target(self, base, name):
        r = self.module_record(name)
        t = self.syncTargetFe if (r and r["type"] == "fe") else self.syncTargetBe
        return Path(base) / t / name
