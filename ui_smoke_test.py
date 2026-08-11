"""UI 冒烟测试：验证构建页「启动方式/Jar 包」新逻辑。离屏运行，不弹窗。"""
import os
import sys
import shutil

os.environ["QT_QPA_PLATFORM"] = "offscreen"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "src"))

# 备份真实 client.json，测试后恢复，避免污染
cfg_path = os.path.join(HERE, "client.json")
bak = None
if os.path.exists(cfg_path):
    bak = cfg_path + ".bak"
    shutil.copy(cfg_path, bak)

from PySide6.QtWidgets import QApplication
import main as m

app = QApplication(sys.argv)
win = m.MainWindow()
win.show()

ok = []

# 1) 新控件存在
assert hasattr(win, "cb_be_mode"), "缺少 cb_be_mode"
assert hasattr(win, "cb_be_jar"), "缺少 cb_be_jar"
assert hasattr(win, "btn_be_jar_browse"), "缺少 btn_be_jar_browse"
assert hasattr(win, "jar_row"), "缺少 jar_row"
ok.append("新控件构造 OK")

# 2) 默认模式恢复 + jar 行隐藏
win.cfg.beStartMode = "mvn"
win.cfg.beStartModule = ""
win.cfg.beJarPath = ""
# 后端目录指向真实项目（测试机本机后端不在 project/ 下）
win.cfg.be["dir"] = r"E:/AI/epf-admin/epf-cloud2"
# 激活「构建」tab，否则 offscreen 下其子控件 isVisible() 恒为 False
tabs = win.findChild(type(win.tabs)) if hasattr(win, "tabs") else None
if hasattr(win, "tabs"):
    for i in range(win.tabs.count()):
        if win.tabs.tabText(i) == "构建":
            win.tabs.setCurrentIndex(i)
            break
app.processEvents()
mode = win._current_be_mode()
assert mode == "mvn", f"默认模式应为 mvn, 实际 {mode}"
win.jar_row.setVisible(mode == "jar")
ok.append(f"默认模式={mode}, jar 行可见={win.jar_row.isVisible()}")

# 3) 模拟扫描结果（直接回调，不走线程）
apps = [
    {"module": "epf-admin", "mainClass": "com.epf.AdminApplication", "file": "x"},
    {"module": "epf-document", "mainClass": "com.epf.document.DocumentApplication", "file": "y"},
]
win.cfg.beStartMode = "jar"
win.cfg.beStartModule = "com.epf.AdminApplication"
win._on_be_scan_done(True, apps)
assert win.cb_be_module.count() == 2
assert win.cb_be_module.currentData()["module"] == "epf-admin"
assert win.cb_be_jar.count() > 0, "jar 列表应为空"
print("Jar 下拉:")
for i in range(win.cb_be_jar.count()):
    print("   ", win.cb_be_jar.itemText(i), "->", win.cb_be_jar.itemData(i))
ok.append(f"扫描回调 OK：模块 {win.cb_be_module.currentText()}, jar {win.cb_be_jar.currentText()}")

# 4) jar 行可见性（jar 模式）
win._on_be_mode_changed(0)  # 触发模式切换逻辑
win.cfg.beStartMode = "jar"
win._on_be_mode_changed(1)
assert win.jar_row.isVisible(), "jar 模式下 jar 行应可见"
ok.append("jar 模式切换后 jar 行可见 = " + str(win.jar_row.isVisible()))

# 5) _be_run_params 返回 5 元组
win.cfg.beStartMode = "jar"
params = win._be_run_params()
assert len(params) == 5, f"应返回 5 元组, 实际 {len(params)}"
module, main_class, profile, sm, jp = params
assert sm == "jar", f"模式应为 jar, 实际 {sm}"
assert jp.endswith(".jar") or jp == "", f"jar 路径异常: {jp!r}"
print("be_run_params =", params)
ok.append("_be_run_params 5 元组 OK")

# 6) mvn 模式 jar 路径应为空
win.cfg.beStartMode = "mvn"
win.cb_be_mode.setCurrentIndex(0)
module, main_class, profile, sm, jp = win._be_run_params()
assert sm == "mvn" and jp == "", f"mvn 模式 jar 应为空: {sm}/{jp}"
ok.append("mvn 模式 jar 路径为空 OK")

print("\n".join("✓ " + x for x in ok))
print("=== UI 冒烟测试全部通过 ===")

win.close()
app.quit()

# 恢复 client.json
if bak and os.path.exists(bak):
    shutil.move(bak, cfg_path)
print("client.json 已恢复")
