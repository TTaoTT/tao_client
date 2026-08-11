p = "src/main.py"
s = open(p, encoding="utf-8").read()
assert "from PySide6.QtCore import Qt, QFileSystemWatcher, QTimer" in s
s = s.replace(
    "from PySide6.QtCore import Qt, QFileSystemWatcher, QTimer",
    "from PySide6.QtCore import Qt, QFileSystemWatcher, QTimer, QThread", 1)

workers = '''class GitWorker(QThread):
    # 后台读取 git 信息，避免阻塞 UI 主线程。mode=card 取卡片摘要，mode=read 取完整信息。
    done = Signal(str, object)

    def __init__(self, base, cfg, which, proj, mode):
        super().__init__()
        self.base = base
        self.cfg = cfg
        self.which = which
        self.proj = proj
        self.mode = mode

    def run(self):
        result = None
        try:
            if (self.proj / ".git").exists():
                g = git_util.info(self.proj)
                if self.mode == "card":
                    upd = project_env.last_update(self.base, self.cfg, self.which)
                    result = {"ok": True, "remote": g.get("remote") or "",
                              "branch": g.get("branch") or "", "upd": upd}
                else:
                    result = g
        except Exception:
            result = None
        self.done.emit(self.which, result)


class SyncWorker(QThread):
    # 后台把模块复制到总体项目，避免大模块复制时界面卡顿。
    progress = Signal(str, str)

    def __init__(self, base, cfg, names):
        super().__init__()
        self.base = base
        self.cfg = cfg
        self.names = names

    def run(self):
        for name in self.names:
            mtype = self.cfg.module_type(name) or "fe"
            try:
                sync.sync_module(self.base, self.cfg, name)
                self.progress.emit(mtype, "自动同步 " + name + " -> 总体项目")
            except Exception as e:
                self.progress.emit(mtype, "[自动同步失败] " + name + ": " + str(e))


'''

assert "class MainWindow(QMainWindow):" in s
s = s.replace("class MainWindow(QMainWindow):", workers + "class MainWindow(QMainWindow):", 1)
open(p, "w", encoding="utf-8").write(s)
print("STEP1 OK")
