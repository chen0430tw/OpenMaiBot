"""麦麦一键包 · 控制台窗口

把 NapCat / Adapter / 麦麦主程序 收进一个窗口统一管理：
- 每个服务独立的 启动 / 停止 / 重启 与状态显示
- 各服务输出分标签页显示（另有合并的「总览」页），不再弹出多个黑色命令行窗口
- 快捷打开 WebUI、配置文件与目录

用法：双击 "![[麦麦控制台.bat"，或  runtime\\python31211\\bin\\pythonw.exe launcher_gui.py
"""

from __future__ import annotations

import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

ROOT = Path(__file__).resolve().parent
MODULES = ROOT / "modules"
PYTHON = ROOT / "runtime" / "python31211" / "bin" / "python.exe"
NAPCAT_DIR = MODULES / "napcat"
ADAPTER_DIR = MODULES / "MaiBot-Napcat-Adapter"
MAIBOT_DIR = MODULES / "MaiBot"

CREATE_NO_WINDOW = 0x08000000
MAX_LINES = 4000
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# ---------------------------------------------------------------- 配色
BG = "#1e1f22"
PANEL = "#2b2d31"
FG = "#dcdde1"
MUTED = "#8e9297"
ACCENT = "#5865f2"
GREEN = "#3ba55d"
YELLOW = "#faa61a"
RED = "#ed4245"
GREY = "#6d6f78"
SERVICE_COLORS = {"napcat": "#57c7ff", "adapter": "#c792ea", "maibot": "#f78c6c"}


# ---------------------------------------------------------------- 工具函数
def read_qq_number() -> str:
    """从麦麦配置 [bot] qq_account 读取机器人 QQ 号"""
    try:
        import tomllib

        with open(MAIBOT_DIR / "config" / "bot_config.toml", "rb") as f:
            return str(tomllib.load(f).get("bot", {}).get("qq_account", "") or "")
    except Exception:
        return ""


def read_napcat_token() -> str:
    """读取 NapCat WebUI token（最新修改的 webui.json）"""
    files = sorted(
        (NAPCAT_DIR / "versions").glob("*/resources/app/napcat/config/webui.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for f in files:
        try:
            token = json.loads(f.read_text(encoding="utf-8")).get("token")
            if token:
                return str(token)
        except Exception:
            continue
    return ""


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def port_owner(port: int):
    """返回监听该端口的进程（psutil.Process），找不到或 psutil 不可用时返回 None"""
    try:
        import psutil

        for conn in psutil.net_connections(kind="tcp"):
            if conn.laddr and conn.laddr.port == port and conn.status == psutil.CONN_LISTEN and conn.pid:
                return psutil.Process(conn.pid)
    except Exception:
        pass
    return None


def describe(proc) -> str:
    try:
        cmd = " ".join(proc.cmdline()) or proc.name()
    except Exception:
        cmd = "?"
    return f"PID {proc.pid}: {cmd[:160]}"


def belongs_to_onekey(proc) -> bool:
    """进程是否属于本一键包（按可执行文件/工作目录/命令行路径判断，不按进程名，
    避免误关用户自己的 QQ.exe）"""
    root = str(ROOT).lower()
    try:
        candidates = [proc.exe(), proc.cwd(), " ".join(proc.cmdline())]
    except Exception:
        return False
    return any(root in (c or "").lower() for c in candidates)


def kill_onekey_tree(proc) -> list[str]:
    """结束进程树；若祖先是本包的 NapCatWinBootMain，连同它一起结束。返回被结束的描述"""
    target = proc
    try:
        for parent in proc.parents():
            if parent.name().lower().startswith("napcatwinbootmain") and belongs_to_onekey(parent):
                target = parent
    except Exception:
        pass
    killed = [describe(target)]
    subprocess.run(
        ["taskkill", "/PID", str(target.pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
    return killed


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def level_of(line: str) -> str:
    up = line.upper()
    if "ERROR" in up or "TRACEBACK" in up or "CRITICAL" in up or "异常！" in line or "失败" in line:
        return "error"
    if "WARN" in up or "警告" in line:
        return "warn"
    if "SUCCESS" in up or "成功" in line or "已连接" in line:
        return "ok"
    return "info"


# ---------------------------------------------------------------- 服务
class Service:
    def __init__(self, key: str, title: str, cwd: Path, port: int, port_label: str):
        self.key = key
        self.title = title
        self.cwd = cwd
        self.port = port
        self.port_label = port_label
        self.proc: subprocess.Popen | None = None
        self.exit_code: int | None = None
        self.started_at: float | None = None
        self.pending = False  # 正在清理占用端口的旧进程，随后会启动

    def command(self) -> list[str]:
        raise NotImplementedError

    def env(self) -> dict:
        env = os.environ.copy()
        env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1", FORCE_COLOR="0")
        return env

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, out: "queue.Queue[tuple[str, str]]") -> str | None:
        """启动服务；返回错误信息或 None"""
        if self.running:
            return f"{self.title} 已在运行"
        try:
            cmd = self.command()
        except RuntimeError as e:
            return str(e)
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(self.cwd),
                env=self.env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:  # noqa: BLE001
            self.proc = None
            return f"{self.title} 启动失败: {e}"
        self.exit_code = None
        self.started_at = time.time()
        proc = self.proc
        threading.Thread(target=self._pump, args=(proc, out), daemon=True).start()
        out.put((self.key, f"▶ 已启动 {self.title} (PID {proc.pid})  命令: {' '.join(cmd)}"))
        return None

    def _pump(self, proc: subprocess.Popen, out: "queue.Queue[tuple[str, str]]") -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            line = ANSI_RE.sub("", decode(raw)).rstrip("\r\n")
            if line.strip():
                out.put((self.key, line))
        code = proc.wait()
        if proc is self.proc:
            self.exit_code = code
        out.put((self.key, f"■ {self.title} 已退出，返回码 {code}"))

    def stop(self) -> None:
        if not self.running:
            return
        assert self.proc is not None
        # /T 连同子进程（NapCat 拉起的 QQ.exe）一起结束
        subprocess.run(
            ["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


class NapCatService(Service):
    def __init__(self, qq_getter):
        super().__init__("napcat", "NapCat (QQ)", NAPCAT_DIR, 6099, "WebUI 6099")
        self.qq_getter = qq_getter

    def command(self) -> list[str]:
        qq = self.qq_getter().strip()
        if not qq.isdigit():
            raise RuntimeError("请先在上方填写机器人 QQ 号")
        exe = NAPCAT_DIR / "NapCatWinBootMain.exe"
        if not exe.exists():
            raise RuntimeError(f"找不到 {exe}")
        return [str(exe), qq]


class PythonService(Service):
    def __init__(self, key, title, cwd, script, port, port_label):
        super().__init__(key, title, cwd, port, port_label)
        self.script = script

    def command(self) -> list[str]:
        if not PYTHON.exists():
            raise RuntimeError(f"找不到一键包 Python: {PYTHON}")
        return [str(PYTHON), "-X", "utf8", self.script]


# ---------------------------------------------------------------- 界面
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.queue: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self.qq_var = tk.StringVar(value=read_qq_number())
        self.autoscroll = tk.BooleanVar(value=True)

        # 启动顺序：Adapter → 麦麦 → NapCat（NapCat 主动连 Adapter 的 8095）
        self.services: dict[str, Service] = {
            "adapter": PythonService("adapter", "Adapter", ADAPTER_DIR, "main.py", 8095, "监听 8095"),
            "maibot": PythonService("maibot", "麦麦主程序", MAIBOT_DIR, "bot.py", 8000, "服务 8000"),
            "napcat": NapCatService(self.qq_var.get),
        }
        self.rows: dict[str, dict] = {}
        self.texts: dict[str, tk.Text] = {}

        self._setup_style()
        self._build()
        self._log("all", "控制台已就绪。点「全部启动」按 Adapter → 麦麦 → NapCat 的顺序启动。")
        for svc in self.services.values():
            if port_open(svc.port):
                owner = port_owner(svc.port)
                if owner is not None and belongs_to_onekey(owner):
                    self._log(svc.key, f"⚠ 端口 {svc.port} 被残留的 {svc.title} 占用（{describe(owner)}），启动时会自动关闭它。")
                else:
                    who = describe(owner) if owner is not None else "未知进程"
                    self._log(svc.key, f"⚠ 端口 {svc.port} 被其他程序占用（{who}），启动时会先询问是否关闭。")
        self.root.after(100, self._drain)
        self.root.after(1000, self._refresh_status)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------ 样式
    def _setup_style(self):
        self.root.title("麦麦控制台")
        self.root.geometry("1100x720")
        self.root.minsize(860, 520)
        self.root.configure(bg=BG)
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=FG, font=("Microsoft YaHei UI", 10))
        st.configure("Panel.TFrame", background=PANEL)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Panel.TLabel", background=PANEL, foreground=FG)
        st.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Microsoft YaHei UI", 9))
        st.configure("Title.TLabel", background=BG, foreground=FG, font=("Microsoft YaHei UI", 15, "bold"))
        st.configure("Name.TLabel", background=PANEL, foreground=FG, font=("Microsoft YaHei UI", 11, "bold"))
        st.configure("TButton", background="#3a3c43", foreground=FG, borderwidth=0, padding=(10, 4))
        st.map("TButton", background=[("active", "#4a4d55"), ("disabled", "#2f3136")], foreground=[("disabled", GREY)])
        st.configure("Accent.TButton", background=ACCENT, foreground="white")
        st.map("Accent.TButton", background=[("active", "#4752c4")])
        st.configure("Danger.TButton", background="#a13234", foreground="white")
        st.map("Danger.TButton", background=[("active", "#c03537")])
        st.configure("TEntry", fieldbackground="#383a40", foreground=FG, insertcolor=FG, borderwidth=0)
        st.configure("TCheckbutton", background=BG, foreground=MUTED)
        st.map("TCheckbutton", background=[("active", BG)])
        st.configure("Small.TButton", padding=(2, 4))
        st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 5),
                     lightcolor=PANEL, bordercolor=BG, focuscolor=PANEL)
        st.map("TNotebook.Tab",
               background=[("selected", ACCENT), ("active", "#3a3c43")],
               foreground=[("selected", "white"), ("active", FG)],
               lightcolor=[("selected", ACCENT)])
        st.configure("Vertical.TScrollbar", background="#3a3c43", troughcolor="#111214",
                     bordercolor="#111214", arrowcolor=MUTED, lightcolor="#3a3c43", darkcolor="#3a3c43")
        st.map("Vertical.TScrollbar", background=[("active", "#4a4d55")])

    # ------------------------------------------------ 布局
    def _build(self):
        top = ttk.Frame(self.root, padding=(14, 10, 14, 4))
        top.pack(fill="x")
        ttk.Label(top, text="麦麦控制台", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="   机器人QQ：").pack(side="left")
        ttk.Entry(top, textvariable=self.qq_var, width=14).pack(side="left")
        ttk.Button(top, text="全部停止", style="Danger.TButton", command=self.stop_all).pack(side="right")
        ttk.Button(top, text="全部启动", style="Accent.TButton", command=self.start_all).pack(side="right", padx=6)

        cards = ttk.Frame(self.root, padding=(14, 4))
        cards.pack(fill="x")
        for i, key in enumerate(["napcat", "adapter", "maibot"]):
            cards.columnconfigure(i, weight=1, uniform="card")
            self._build_card(cards, i, self.services[key])

        tools = ttk.Frame(self.root, padding=(14, 6, 14, 2))
        tools.pack(fill="x")
        for text, cmd in [
            ("麦麦 WebUI", lambda: webbrowser.open("http://127.0.0.1:8001")),
            ("NapCat WebUI", self.open_napcat_webui),
            ("麦麦配置", lambda: self.open_path(MAIBOT_DIR / "config" / "bot_config.toml")),
            ("模型配置", lambda: self.open_path(MAIBOT_DIR / "config" / "model_config.toml")),
            ("适配器配置", lambda: self.open_path(ADAPTER_DIR / "config.toml")),
            ("打开目录", lambda: self.open_path(ROOT)),
        ]:
            ttk.Button(tools, text=text, command=cmd).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(tools, text="自动滚动", variable=self.autoscroll).pack(side="right")
        ttk.Button(tools, text="清空当前页", command=self.clear_current).pack(side="right", padx=6)

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=14, pady=(4, 12))
        for key, title in [("all", "总览"), ("napcat", "NapCat"), ("adapter", "Adapter"), ("maibot", "麦麦")]:
            frame = ttk.Frame(self.nb)
            text = tk.Text(
                frame, bg="#111214", fg=FG, insertbackground=FG, relief="flat", wrap="char",
                font=("Consolas", 10), padx=8, pady=6, state="disabled",
            )
            sb = ttk.Scrollbar(frame, command=text.yview)
            text.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            text.pack(side="left", fill="both", expand=True)
            text.tag_configure("error", foreground=RED)
            text.tag_configure("warn", foreground=YELLOW)
            text.tag_configure("ok", foreground=GREEN)
            text.tag_configure("info", foreground=FG)
            text.tag_configure("meta", foreground=ACCENT)
            for k, c in SERVICE_COLORS.items():
                text.tag_configure(f"src_{k}", foreground=c)
            self.nb.add(frame, text=title)
            self.texts[key] = text

    def _build_card(self, parent, col, svc: Service):
        card = ttk.Frame(parent, style="Panel.TFrame", padding=(12, 10))
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
        head = ttk.Frame(card, style="Panel.TFrame")
        head.pack(fill="x")
        dot = tk.Canvas(head, width=12, height=12, bg=PANEL, highlightthickness=0)
        oval = dot.create_oval(1, 1, 11, 11, fill=GREY, outline="")
        dot.pack(side="left", padx=(0, 6))
        ttk.Label(head, text=svc.title, style="Name.TLabel").pack(side="left")
        status = ttk.Label(card, text="未启动", style="Panel.TLabel")
        status.pack(anchor="w", pady=(6, 0))
        detail = ttk.Label(card, text=svc.port_label, style="Muted.TLabel")
        detail.pack(anchor="w")
        btns = ttk.Frame(card, style="Panel.TFrame")
        btns.pack(fill="x", pady=(8, 0))
        b_start = ttk.Button(btns, text="启动", style="Small.TButton", command=lambda: self.start(svc.key))
        b_stop = ttk.Button(btns, text="停止", style="Small.TButton", command=lambda: self.stop(svc.key))
        b_restart = ttk.Button(btns, text="重启", style="Small.TButton", command=lambda: self.restart(svc.key))
        b_log = ttk.Button(btns, text="日志", style="Small.TButton", command=lambda: self.show_tab(svc.key))
        for i, b in enumerate((b_start, b_stop, b_restart, b_log)):
            btns.columnconfigure(i, weight=1, uniform="btn")
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
        self.rows[svc.key] = dict(dot=dot, oval=oval, status=status, detail=detail,
                                  start=b_start, stop=b_stop, restart=b_restart)

    # ------------------------------------------------ 操作
    def start(self, key: str):
        svc = self.services[key]
        if svc.running or svc.pending:
            return
        if port_open(svc.port):
            owner = port_owner(svc.port)
            if owner is None:
                self._log(key, f"✖ 端口 {svc.port} 已被占用，但找不到占用的进程，无法自动关闭。请手动处理后再启动。")
                return
            if belongs_to_onekey(owner):
                self._log(key, f"⚠ 端口 {svc.port} 被本一键包的残留进程占用，自动关闭：{describe(owner)}")
            elif not messagebox.askyesno(
                "麦麦控制台",
                f"端口 {svc.port} 被其他程序占用：\n\n{describe(owner)}\n\n"
                f"它不属于本一键包。要关闭它并启动 {svc.title} 吗？",
                icon="warning",
            ):
                self._log(key, f"✖ 端口 {svc.port} 被占用（{describe(owner)}），已取消启动。")
                return
            else:
                self._log(key, f"⚠ 按你的确认关闭占用端口 {svc.port} 的程序：{describe(owner)}")
            svc.pending = True
            self._refresh_status(reschedule=False)
            threading.Thread(target=self._free_port_then_start, args=(key, owner), daemon=True).start()
            return
        self._do_start(key)

    def _free_port_then_start(self, key: str, owner):
        svc = self.services[key]
        try:
            for desc in kill_onekey_tree(owner):
                self.queue.put((key, f"⏹ 已结束 {desc}"))
            for _ in range(40):  # 最多等 10 秒让端口释放
                if not port_open(svc.port):
                    break
                time.sleep(0.25)
            else:
                self.queue.put((key, f"✖ 端口 {svc.port} 仍被占用，放弃启动。"))
                return
            time.sleep(0.5)
            self.root.after(0, lambda: self._do_start(key))
        finally:
            # _do_start 在主线程执行；先让它把进程拉起再清除 pending，避免「全部启动」误判
            self.root.after(0, lambda: setattr(svc, "pending", False))

    def _do_start(self, key: str):
        err = self.services[key].start(self.queue)
        if err:
            self._log(key, f"✖ {err}")
            if "QQ" in err:
                messagebox.showwarning("麦麦控制台", err)
        self._refresh_status(reschedule=False)

    def stop(self, key: str):
        svc = self.services[key]
        if not svc.running:
            return
        self._log(key, f"⏹ 正在停止 {svc.title} …")
        threading.Thread(target=svc.stop, daemon=True).start()

    def restart(self, key: str):
        svc = self.services[key]

        def run():
            if svc.running:
                self.queue.put((key, f"⟳ 正在重启 {svc.title} …"))
                svc.stop()
            self.root.after(0, lambda: self.start(key))

        threading.Thread(target=run, daemon=True).start()

    def start_all(self):
        def run():
            for key, wait_port in [("adapter", 8095), ("maibot", 8000), ("napcat", None)]:
                if self.services[key].running:
                    continue
                svc = self.services[key]
                self.root.after(0, lambda k=key: self.start(k))
                if wait_port:  # 等「我们自己启动的进程」端口就绪再启动下一个，最多 60 秒
                    time.sleep(0.5)
                    for _ in range(120):
                        if svc.pending:  # 正在清理占用端口的旧进程，此时端口开着也不算就绪
                            time.sleep(0.5)
                            continue
                        if not svc.running or port_open(wait_port):
                            break
                        time.sleep(0.5)

        threading.Thread(target=run, daemon=True).start()

    def stop_all(self):
        # 反向顺序停止
        for key in ["napcat", "maibot", "adapter"]:
            self.stop(key)

    def show_tab(self, key: str):
        self.nb.select(["all", "napcat", "adapter", "maibot"].index(key))

    def clear_current(self):
        text = self.texts[["all", "napcat", "adapter", "maibot"][self.nb.index("current")]]
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.configure(state="disabled")

    def open_path(self, path: Path):
        if not path.exists():
            messagebox.showerror("麦麦控制台", f"找不到：{path}")
            return
        os.startfile(str(path))  # noqa: S606

    def open_napcat_webui(self):
        token = read_napcat_token()
        url = "http://127.0.0.1:6099/webui" + (f"/web_login?token={token}" if token else "")
        webbrowser.open(url)

    # ------------------------------------------------ 日志
    def _log(self, key: str, line: str):
        self.queue.put((key, line))

    def _append(self, text: tk.Text, parts: list[tuple[str, str]]):
        at_bottom = text.yview()[1] > 0.999
        text.configure(state="normal")
        for s, tag in parts:
            text.insert("end", s, tag)
        lines = int(text.index("end-1c").split(".")[0])
        if lines > MAX_LINES:
            text.delete("1.0", f"{lines - MAX_LINES}.0")
        text.configure(state="disabled")
        if self.autoscroll.get() and at_bottom:
            text.see("end")

    def _drain(self):
        batches: dict[str, list] = {k: [] for k in self.texts}
        n = 0
        while n < 800:
            try:
                key, line = self.queue.get_nowait()
            except queue.Empty:
                break
            n += 1
            lvl = "meta" if line[:1] in "▶■⏹⟳✖⚠" else level_of(line)
            if key in batches and key != "all":
                batches[key].append((line + "\n", lvl))
            tag = f"src_{key}" if key in SERVICE_COLORS else "meta"
            label = {"napcat": "NapCat ", "adapter": "Adapter", "maibot": "麦麦   "}.get(key, "控制台 ")
            batches["all"] += [(f"[{label}] ", tag), (line + "\n", lvl)]
        for key, parts in batches.items():
            if parts:
                self._append(self.texts[key], parts)
        self.root.after(100 if n < 800 else 10, self._drain)

    # ------------------------------------------------ 状态
    def _refresh_status(self, reschedule: bool = True):
        for key, svc in self.services.items():
            r = self.rows[key]
            ready = port_open(svc.port) if svc.running else False
            if svc.pending:
                color, text, detail = YELLOW, "正在关闭旧进程…", f"{svc.port_label} 被占用，清理后自动启动"
            elif svc.running:
                up = int(time.time() - (svc.started_at or time.time()))
                color, text = (GREEN, "运行中") if ready else (YELLOW, "启动中…")
                detail = f"PID {svc.proc.pid} · {svc.port_label}{' ✓' if ready else ''} · 已运行 {up // 60}分{up % 60}秒"
            elif svc.exit_code is not None:
                color, text = RED, f"已退出（返回码 {svc.exit_code}）"
                detail = svc.port_label
            else:
                color, text, detail = GREY, "未启动", svc.port_label
            r["dot"].itemconfigure(r["oval"], fill=color)
            r["status"].configure(text=text)
            r["detail"].configure(text=detail)
            r["start"].state(["disabled"] if (svc.running or svc.pending) else ["!disabled"])
            r["stop"].state(["!disabled"] if svc.running else ["disabled"])
        if reschedule:
            self.root.after(1000, self._refresh_status)

    def _on_close(self):
        running = [s.title for s in self.services.values() if s.running]
        if running and not messagebox.askyesno(
            "麦麦控制台", "关闭窗口会同时停止：\n" + "、".join(running) + "\n\n确定退出吗？"
        ):
            return
        for key in ["napcat", "maibot", "adapter"]:
            self.services[key].stop()
        self.root.destroy()


def main():
    if sys.platform != "win32":
        print("该控制台仅支持 Windows")
        return
    try:  # 高 DPI 下字体清晰
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    app = App(root)
    if "--start" in sys.argv:  # 打开窗口后自动「全部启动」
        root.after(500, app.start_all)
    root.mainloop()


if __name__ == "__main__":
    main()
