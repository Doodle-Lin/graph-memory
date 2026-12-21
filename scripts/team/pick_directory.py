"""Run native dialogs in a separate main thread; only the user selects repo and tests."""
import json
import sys
import tkinter as tk
from tkinter import filedialog, messagebox


def pick(repair):
    window = tk.Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    try:
        title = "选择可信的 Git 仓库根目录" if repair else "选择项目文件夹"
        repo = filedialog.askdirectory(parent=window, mustexist=True, title=title) or ""
        if not repo or not repair:
            return repo, False
        test = messagebox.askyesnocancel("创建独立 Git 工作区",
            f"{repo}\n\n同时运行 Python unittest 测试？\n是：执行仓库代码，拥有本机用户权限，仅用于可信项目。\n否：只暂存并检查 Git 差异。\n取消：不创建工作区。\n\n不会提交、推送或合并。",
            default="no", parent=window)
        return (repo, test) if test is not None else ("", False)
    finally:
        window.destroy()


if __name__ == "__main__":
    print(json.dumps(pick("--repair" in sys.argv)))
