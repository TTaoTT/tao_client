# EPF 客户端（Windows 模块管理器）

用 Python + PySide6 实现的本地桌面客户端，安装目录内含三套环境：

1. **运行环境**：便携版 Node，首次在「设置」里下载解压到 `runtime/node/`。
2. **总体项目环境**：`git clone` 主项目到 `project/`，`src/modules/` 在本项目 `.gitignore` 中忽略。
3. **模块环境**：`modules/<name>/`，每个都是独立 git 仓库，可提交推送。

运行时用自带 Node 在 `project/` 执行 `npm run dev`（或 build/preview）。

## 目录结构
```
EPFClient/
├─ EPFClient.exe        # PyInstaller 打包产物
├─ client.json          # 运行时配置（自动从 example 复制）
├─ runtime/node/        # 运行环境
├─ project/             # 总体项目环境
│  └─ src/modules/      # 模块落点（被忽略）
├─ modules/             # 模块环境（各独立仓库）
└─ config/client.json.example
```

## 使用
1. `pip install -r requirements.txt`
2. 运行：`python src/main.py`（开发）或打包后双击 `EPFClient.exe`
3. 设置页填「项目 git 地址」，点「安装 Node 运行环境」
4. 「项目」页克隆主项目（自动按 `modules.manifest.json` 同步所需模块）
5. 「模块」页添加/同步/提交模块
6. 「运行」页启动总体项目

## 后端启动方式（构建页）
- **源码运行 (mvn)**：`mvn spring-boot:run`，每次启动前会重新编译，适合改代码调试。
- **Jar 包运行 (java -jar)**：直接启动打好的包（默认选中当前模块 `target/*-execute.jar`，也可浏览任意 jar），启动快、无需 Maven 编译；若未打包会提示先点「打包(package)」。
- 「启动模块 / 配置文件 / 启动方式 / Jar 包」的选择都会记住，下次打开客户端自动恢复（存于 `client.json`）。

## 模块自动同步
主项目根目录放 `modules.manifest.json`：
```json
{ "modules": [ { "name": "module-a", "gitUrl": "https://.../module-a.git", "branch": "main" } ] }
```
克隆/拉取项目后，客户端自动 clone 缺失模块并同步进 `src/modules/`。

## 同步方式
默认「复制快照」：`modules/<name>` 复制到 `<syncTarget>/<name>`，忽略 `.git`。
`syncTarget` 可在设置中改为任意相对安装根的路径。

## 打包
```
pyinstaller build/epf_client.spec
```
产物 `dist/EPFClient/` 即客户端安装文件夹（可用 NSIS 进一步封装为安装包）。
