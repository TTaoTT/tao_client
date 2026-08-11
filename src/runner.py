"""运行器：前端用 Node/npm，后端用 JDK+Maven（或 java -jar）。放在后台线程避免卡 UI。

CustomTkinter 版：以 RunProcess 替代原 QThread 版 RunThread。
- start(on_log, on_finished) 启动线程；
- on_log(line)/on_finished(code) 由调用方保证线程安全（一般经 UI 的 after 回主线程）。
"""
import io
import os
import re
import signal as _signal
import subprocess
import threading
from pathlib import Path

import runtime

# 去除 ANSI 颜色转义（npm/vite/mvn 输出里的 \x1b[...m），让控制台干净
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _kill_tree(proc):
    """杀掉整棵进程树（含 cmd -> node/vite、mvn -> java 子进程）。

    Windows 下 Popen 跑的是 cmd /c npm.cmd / mvn.cmd，terminate() 只能杀外层 cmd，
    真正干活的后台进程会残留，因此用 taskkill /T /F 连带子进程一起杀。
    """
    if proc is None or proc.poll() is not None:
        return
    pid = proc.pid
    if os.name == "nt":
        # 隐藏窗口标志：避免 taskkill 弹出黑色 DOS 窗
        kw = {}
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kw["startupinfo"] = si
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw,
        )
    else:
        try:
            os.killpg(os.getpgid(pid), _signal.SIGTERM)
        except Exception:  # noqa: BLE001
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass


class RunProcess:
    """一个后台运行任务（前端 npm / 后端 mvn 或 java -jar）。"""

    def __init__(self, base_dir, cfg, kind, action, module="", main_class="", profile="",
                 fe_mode="", start_mode="mvn", jar_path=""):
        self.base_dir = base_dir
        self.cfg = cfg
        self.kind = kind  # "fe" / "be"
        self.action = action  # fe: install/dev/build/preview; be: install/compile/run/package
        self.module = module        # 后端：Maven 子模块名（epf-admin / epf-document ...）
        self.main_class = main_class  # 后端：@SpringBootApplication 主类全限定名
        self.profile = profile      # 后端：Spring profile（application-dev.yml -> dev）
        self.fe_mode = fe_mode      # 前端：vite --mode（.env.* 对应环境）
        self.start_mode = start_mode  # 后端启动方式："mvn"（spring-boot:run 源码）/ "jar"（java -jar）
        self.jar_path = jar_path    # 后端：jar 包运行时的包路径（start_mode == "jar" 时必填）
        self.proc = None
        self._t = None
        self._on_log = None
        self._on_finished = None

    def start(self, on_log, on_finished):
        self._on_log = on_log
        self._on_finished = on_finished
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def is_running(self):
        return self._t is not None and self._t.is_alive()

    def stop(self):
        _kill_tree(self.proc)

    def _run(self):
        env = runtime.build_tool_env(self.base_dir, self.cfg)
        if self.kind == "be":
            # 强制 Java/Maven 子进程输出 UTF-8（Windows 默认 GBK 会导致中文日志乱码）。
            # 客户端统一按 UTF-8 解码；JDK 9+ 尊重 sun.stdout.encoding / file.encoding。
            _java_utf8 = "-Dfile.encoding=UTF-8 -Dsun.stdout.encoding=UTF-8 -Dsun.stderr.encoding=UTF-8"
            env["JAVA_TOOL_OPTIONS"] = (_java_utf8 + " " + env.get("JAVA_TOOL_OPTIONS", "")).strip()
        wd = self._work_dir()
        if not Path(wd).exists():
            self._on_log(f"[错误] 项目目录不存在：{wd}\n   请在「设置」页填写正确的前端/后端项目目录，或先克隆项目。")
            self._on_finished(-1)
            return
        try:
            cmd = self._build_cmd(env)
            cmd = wrap_cmd_windows(cmd)  # Windows 下 .cmd/.bat 须经 cmd.exe /c 包装
        except Exception as e:  # noqa: BLE001
            self._on_log(f"[运行错误] {e}")
            self._on_finished(-1)
            return
        # Windows 下默认给子进程加「无窗口」标志，避免弹黑色命令行窗口
        kwargs = dict(
            cwd=str(wd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = si
        try:
            self.proc = subprocess.Popen(cmd, **kwargs)
            # 以二进制读取，再用 UTF-8 + errors='replace' 解码，避免 Windows 控制台非 GBK 字节崩溃
            stream = io.TextIOWrapper(self.proc.stdout, encoding="utf-8", errors="replace")
            for raw_line in stream:
                line = _ANSI_RE.sub("", raw_line).rstrip()
                self._on_log(line)
            self.proc.wait()
            self._on_finished(self.proc.returncode)
        except Exception as e:  # noqa: BLE001
            self._on_log(f"[运行错误] {e}")
            self._on_finished(-1)

    def _work_dir(self):
        """工作目录：后端选择启动模块时切到对应 Maven 子模块目录。"""
        proj = self.cfg.be_dir(self.base_dir) if self.kind == "be" else self.cfg.fe_dir(self.base_dir)
        if self.kind == "be" and self.module:
            sub = Path(proj) / self.module
            if sub.exists():
                proj = sub
        return proj

    def _build_cmd(self, env):
        if self.kind == "fe":
            proj = self.cfg.fe_dir(self.base_dir)
            npm = "npm.cmd" if os.name == "nt" else "npm"
            mapping = {
                "install": [npm, "install"],
                "dev": [npm, "run", "dev"],
                "build": [npm, "run", "build"],
                "preview": [npm, "run", "preview"],
            }
            cmd = list(mapping.get(self.action, [npm, "run", "dev"]))
            # 前端环境选择：vite --mode <env>（等价 Spring profile）
            if self.fe_mode and self.fe_mode != "default" and self.action in ("dev", "build", "preview"):
                cmd = cmd + ["--", "--mode", self.fe_mode]
            return cmd
        mvn = "mvn.cmd" if os.name == "nt" else "mvn"
        if self.action == "install":
            # 安装到本地仓库 .m2（不 clean，避免运行中后端持 target 文件锁导致失败）。
            # 改依赖模块(如 epf-manager/epf-admin)后必须先 install，运行方(epf-project)才能取到新代码。
            return [mvn, "install", "-DskipTests"]
        if self.action == "compile":
            return [mvn, "compile"]
        if self.action == "package":
            return [mvn, "clean", "package", "-DskipTests"]
        # run
        if self.start_mode == "jar":
            # 直接启动打好的包（java -jar），不经过 Maven 编译，启动快。
            java = "java.exe" if os.name == "nt" else "java"
            if not self.jar_path or not Path(self.jar_path).exists():
                raise RuntimeError(
                    f"Jar 包不存在：{self.jar_path or '(未选择)'}。请先在「构建」页执行「打包(package)」，"
                    f"或重新扫描/浏览选择一个 jar 包。"
                )
            cmd = [java, "-jar", str(Path(self.jar_path).resolve())]
            if self.profile and self.profile != "default":
                cmd.append(f"--spring.profiles.active={self.profile}")
            return cmd
        cmd = [mvn, "spring-boot:run"]
        if self.main_class:
            cmd.append(f"-Dspring-boot.run.main-class={self.main_class}")
        if self.profile and self.profile != "default":
            cmd.append(f"-Dspring-boot.run.arguments=--spring.profiles.active={self.profile}")
        return cmd


def wrap_cmd_windows(cmd):
    """Windows 的 CreateProcess 不能直接执行 .cmd/.bat 批处理（WinError 2），
    必须经 cmd.exe /c 包装——npm.cmd / mvn.cmd 均如此。"""
    if os.name == "nt" and cmd and cmd[0].lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/c"] + cmd
    return cmd
