"""LPMM 长任务运行保护（仅 Windows 生效，其它系统为空操作）

解决长时间跑知识库提取/导入时的几个"莫名暂停/卡顿"问题：

1. 屏幕关闭 / 无人操作后系统进入睡眠或现代待机（Modern Standby），进程和网络被挂起
   -> SetThreadExecutionState 阻止系统睡眠；默认同时保持屏幕常亮（现代待机的笔记本
      一旦熄屏就可能进入待机，只阻止睡眠不一定够）
2. cmd 窗口的"快速编辑模式"：在窗口里点一下就会进入选择状态，程序输出被阻塞直到按回车
   -> 关闭当前控制台的快速编辑模式（退出时恢复）
3. 导入时 CPU 跑满导致整台电脑很卡
   -> 把本进程优先级降为"低于正常"，前台程序优先，后台空闲算力照样用满

可用环境变量调整：
    LPMM_ALLOW_DISPLAY_OFF=1   允许熄屏（仍阻止睡眠）
    LPMM_NORMAL_PRIORITY=1     不降低进程优先级
    LPMM_KEEP_QUICK_EDIT=1     不关闭快速编辑模式
"""

import atexit
import os

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

ENABLE_QUICK_EDIT_MODE = 0x0040
ENABLE_EXTENDED_FLAGS = 0x0080
STD_INPUT_HANDLE = -10

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000

_applied = False


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "y")


def apply_long_task_guard(logger=None) -> None:
    """在长任务开始前调用一次（必须在主线程调用：执行状态是按线程生效的）"""
    global _applied
    if _applied or os.name != "nt":
        return
    _applied = True

    import ctypes
    from ctypes import wintypes

    def _log(msg: str) -> None:
        if logger is not None:
            logger.info(msg)
        else:
            print(msg)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]

    # 1. 阻止睡眠 / 熄屏
    keep_display = not _env_flag("LPMM_ALLOW_DISPLAY_OFF")
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if keep_display else 0)
    kernel32.SetThreadExecutionState.restype = wintypes.DWORD
    kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    if kernel32.SetThreadExecutionState(flags):
        atexit.register(kernel32.SetThreadExecutionState, ES_CONTINUOUS)
        _log("已阻止系统睡眠" + ("并保持屏幕常亮" if keep_display else "（允许熄屏）") + "，任务结束后自动恢复")

    # 2. 关闭控制台快速编辑模式
    if not _env_flag("LPMM_KEEP_QUICK_EDIT"):
        handle = kernel32.GetStdHandle(wintypes.DWORD(STD_INPUT_HANDLE & 0xFFFFFFFF))
        mode = wintypes.DWORD()
        if handle and kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            old_mode = mode.value
            if old_mode & ENABLE_QUICK_EDIT_MODE:
                new_mode = (old_mode & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
                if kernel32.SetConsoleMode(handle, new_mode):
                    atexit.register(kernel32.SetConsoleMode, handle, old_mode)
                    _log("已临时关闭控制台快速编辑模式（防止点击窗口导致程序暂停）")

    # 3. 降低进程优先级
    if not _env_flag("LPMM_NORMAL_PRIORITY"):
        if kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS):
            _log("已将本进程优先级调为“低于正常”，避免电脑整体卡顿")
