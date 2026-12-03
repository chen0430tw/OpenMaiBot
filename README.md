# OpenMaiBot

修复一下麦麦无法打开的问题。

基于 [MaiBotOneKey](https://github.com/DrSmoothl/MaiBotOneKey) 一键包（附加脚本）整理，修复了一键包在迁移/解压后无法启动的问题，新增一个把 NapCat / Adapter / 麦麦收进同一个窗口管理的控制台，并修复了 [MaiBot](https://github.com/MaiM-with-u/MaiBot) LPMM 知识库在嵌入、导入、检索阶段的若干问题（含运行卡顿、熄屏暂停、全角符号实体丢失）。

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

## 修复：LPMM 知识库（MaiBot 补丁）

补丁在 `patches/`，基于 MaiBot 提交 `734dcc53`：

- `patches/maibot-lpmm-embedding-fix.patch`：可直接 `git apply`
- `patches/maibot_src/...`：打好补丁的完整文件，可直接覆盖到 `modules/MaiBot/...`（含新增的 `scripts/lpmm_runtime_guard.py`）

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

### 学习流程卡顿 / 熄屏暂停 / 全角符号实体丢失

5. **熄屏或点一下窗口，学习就暂停**（新增 `scripts/lpmm_runtime_guard.py`，信息提取与 OpenIE 导入开始时自动启用，结束后恢复）
   熄屏后系统睡眠或进入现代待机，进程和网络被挂起；cmd 的「快速编辑模式」下点一下窗口，输出被阻塞直到按回车。
   → 运行期间阻止睡眠并保持屏幕常亮，临时关闭快速编辑模式；进程优先级降为「低于正常」，CPU 跑满时整机不再卡顿。
   可用环境变量关闭：`LPMM_ALLOW_DISPLAY_OFF=1`（允许熄屏）、`LPMM_NORMAL_PRIORITY=1`、`LPMM_KEEP_QUICK_EDIT=1`。

6. **导入越往后越慢**（`src/chat/knowledge/kg_manager.py`、`embedding_store.py`）
   - 更新图时用 list 判断边/节点是否存在，每条边都线性扫描全图，复杂度 O(N²) → 改用 set。
   - 同义词连接逐个实体做向量检索、并逐行 `print` 全部结果 → 批量检索（300 次查询 0.40s → 0.011s），详细结果改写 debug 日志。
   - 嵌入库与实体计数用 `iterrows` 逐行加载并逐行刷新进度条 → 按列一次读入。
   - 信息提取每段打印完整原文 → 只打印前 40 字。

7. **全角空格等字符的实体在检索时被静默丢弃**（`kg_manager.py`）
   关系以 `str(tuple)`（Python repr）存储，检索时却用 `relation[2:-2].split("', '")` 拆回三元组。repr 会转义全角空格（`　`）、反斜杠，含半角单引号时改用双引号包裹，拆出的实体名与原文不一致、哈希对不上；引号还会导致拆出的段数不对而抛 `IndexError`。
   → 用 `ast.literal_eval` 精确还原。实测 35046 条关系：修复前 15 条无法解析、734 条找不到实体，修复后均为 0。存储格式不变，无需重新导入。

8. **问答时实体权重被整个清空**（`kg_manager.py` `kg_search`）
   「取平均相似度前 `qa_ent_filter_top_k` 个实体」的循环遍历的是全部实体，实体数超过 top_k 时全部被删，PPR 只剩文段权重。
   → 只淘汰排在 top_k 之后的实体；检索到的关系里没有任何图内实体时不再因 `max()` 空序列报错。

9. **一条三元组不合格就整段放弃**（`src/chat/knowledge/ie_process.py`）
   模型偶尔输出 4、5 个元素的「三元组」，原逻辑整段重试 3 次后放弃，已花的 API 费用白费。
   → 只丢弃不合格的三元组，保留其余；数字元素转为字符串保留；全部不合格时才重试。用日志中 7796 条真实回复回放：原先判为格式错误的 203 条全部可用，保留 3273 条三元组、丢弃 348 条。

10. **其他**
    - `scripts/raw_data_preprocessor.py`：边遍历边往同一列表追加，返回的文本数是 hash 数的两倍，有重复段落时文本与 hash 错位。
    - `scripts/info_extraction.py`：缓存文件保存失败时在工作线程里 `sys.exit(0)`，丢掉已提取（已付费）的结果。
    - `scripts/import_openie.py`：「是否删除非法文段」提示给 `logger.info` 传了 `end=` 参数。
    - `EmbeddingStore.search_top_k`：查询向量的 L2 归一化作用在临时数组上没生效，相似度不是余弦值（嵌入模型本身输出单位向量时无影响）。

## 已知问题

- 原版 `start.py` 的 `launch_adapter()` 用系统 `python` 启动 Adapter（而不是一键包自带的 Python），系统 Python 没装依赖时 Adapter 会起不来。麦麦控制台不受影响。

## 许可

GPL-3.0，见 [LICENSE](LICENSE)。一键包脚本来自 MaiBotOneKey，补丁针对 MaiBot（均为 GPL-3.0）。
