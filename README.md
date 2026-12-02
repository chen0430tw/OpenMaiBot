# OpenMaiBot

修复一下麦麦无法打开的问题。

基于 [MaiBotOneKey](https://github.com/DrSmoothl/MaiBotOneKey) 一键包（附加脚本）整理，修复了一键包在迁移/解压后无法启动的问题，新增一个把 NapCat / Adapter / 麦麦收进同一个窗口管理的控制台，并修复了 [MaiBot](https://github.com/MaiM-with-u/MaiBot) LPMM 知识库在嵌入阶段的两个问题。

> 本仓库只包含脚本与补丁，**不包含** QQ / NapCat / Python 运行时 / 麦麦本体等二进制与模块（被 `.gitignore` 排除的 `modules/`、`runtime/`），也不包含任何配置文件、密钥或聊天数据。

## 新增：麦麦控制台（`launcher_gui.py`）

双击 `![[麦麦控制台.bat` 打开。

- 每个服务一张卡片：状态灯、PID、端口是否就绪、运行时长，及 启动 / 停止 / 重启 / 日志 按钮
- 「全部启动」按 **Adapter → 麦麦 → NapCat** 的顺序启动，每个等上一个的端口就绪；「全部停止」反向停止（停 NapCat 会连带关闭它拉起的 QQ）
- 各服务输出分标签页显示，另有合并的「总览」页，按来源着色、错误标红；不再弹出多个黑色命令行窗口
- 快捷按钮：麦麦 WebUI、NapCat WebUI（自动带 token 登录）、麦麦配置、模型配置、适配器配置、打开目录
- 端口被占用时：本一键包的残留进程（`D:\MaiBot` 下的旧麦麦 / Adapter / NapCat-QQ）**自动关闭**后再启动；其他程序会弹窗显示 PID 与命令行，确认后才关闭。按路径而非进程名识别，不会误关你自己的 QQ
- 启动参数 `--start`：打开窗口即自动全部启动
- 关闭窗口会（确认后）停止所有服务；只想后台挂着请最小化

只用标准库（tkinter），使用一键包自带的 `runtime\python31211\bin\pythonw.exe` 运行。

## 修复：一键包无法启动 / 闪退

| 问题 | 现象 | 处理 |
|---|---|---|
| 所有 `.bat` 是 LF 换行 | cmd 把含中文的行拆错，`if` 块解析错乱，双击 `点我启动!!!.bat` 一闪而过 | 全部转为 CRLF，并加 `.gitattributes` 固定 `*.bat eol=crlf`，避免再被转换 |
| 缺少 `runtime\python31211\bin\python.exe` | 提示「找不到项目自带的 Python 环境」后退出 | 见下方「重建运行时」 |
| 路径含中文 | `main.py` 的路径检查拒绝启动 | 把一键包放在纯英文路径（如 `D:\MaiBot`） |
| 缺少 `runtime\.initialized` | 被当成首次运行，`update_modules.py` 会对各模块执行 `git reset --hard` + `git clean -fd`，覆盖本地修改 | 已配置好的环境可手动创建该标记文件跳过 |

### 重建运行时

如果迁移后 `runtime\` 丢失，可以用 [uv](https://github.com/astral-sh/uv) 重建一个独立的 Python 3.12：

```powershell
uv python install 3.12
# 把 uv 下载的 cpython-3.12.x 目录整个复制为 runtime\python31211\bin\
runtime\python31211\bin\python.exe -m pip install -r requirements.txt -r modules\MaiBot\requirements.txt -r modules\MaiBot-Napcat-Adapter\requirements.txt httpx
```

（`httpx` 是麦麦 WebUI API 需要但其 `requirements.txt` 未列出的依赖。）

## 修复：LPMM 知识库嵌入阶段（MaiBot 补丁）

补丁在 `patches/`，基于 MaiBot 提交 `734dcc53`：

- `patches/maibot-lpmm-embedding-fix.patch`：可直接 `git apply`
- `patches/maibot_src/src/...`：打好补丁的完整文件，可直接覆盖到 `modules/MaiBot/src/...`

```powershell
cd modules\MaiBot
git apply ..\..\patches\maibot-lpmm-embedding-fix.patch
```

修复内容：

1. **嵌入失败的实体被静默丢弃**（`src/chat/knowledge/embedding_store.py`）
   单条嵌入请求遇到网络抖动/限流失败后不会重试，直接跳过；构建 KG 时这些实体节点「在嵌入库中不存在」，相关三元组随之丢失。全量导入要发约 8 万条请求，丢失会累积。
   → 单条请求最多尝试 3 次，指数退避（1s、2s）。

2. **信息提取时 `Event loop is closed`**（`src/llm_models/utils_model.py`）
   LPMM 脚本每次调用都用 `asyncio.run` 新建并关闭事件循环，但 `lpmm.*` 请求复用了全局缓存的 HTTP 客户端，其连接池绑定在第一个（已关闭的）循环上，后续调用先失败再靠重试成功。
   → `lpmm.*` 请求与 embedding 一样每次使用新客户端。

3. **嵌入模型一致性校验永远失败（相似度 0.0000）**（`src/chat/knowledge/embedding_store.py`）
   首次保存测试向量时若嵌入请求失败（例如 API Key 还没填），空向量会被写进 `data/embedding_model_test.json`；而校验只检查条目「是否存在」不检查「是否为空」，于是之后每次导入都报「嵌入模型与本地存储不一致」，文件也不会自愈。
   → 空向量视同缺失并重新保存；保存时任一测试向量获取失败则不写文件并返回失败。

4. **重复启动时麦麦静默退出、返回码却是 0**（`bot.py`，同在上述 patch 中）
   已有一个麦麦在运行时再启动一个，8000/8001 端口绑定失败；uvicorn 的报错被麦麦关掉的日志吞掉，随后 `sys.exit(1)` 又被最后的 `os._exit(0)` 覆盖，只看到「事件循环已关闭 → 准备退出」。
   → 启动最前面检查 `PORT` / `WEBUI_PORT`，被占用时明确提示并显示占用进程（有 psutil 时），以返回码 1 退出；同时保留 `SystemExit` 的返回码。

验证（20 段样本 + 4 段新提取文本）：信息提取无 `Event loop is closed`；导入后三元组中 559 个实体全部入库、无「实体节点在嵌入库中不存在」警告；检索返回相关段落；注入一次失败后重试成功。

## 已知问题

- 原版 `start.py` 的 `launch_adapter()` 用系统 `python` 启动 Adapter（而不是一键包自带的 Python），系统 Python 没装依赖时 Adapter 会起不来。麦麦控制台不受影响。

## 许可

GPL-3.0，见 [LICENSE](LICENSE)。一键包脚本来自 MaiBotOneKey，补丁针对 MaiBot（均为 GPL-3.0）。
