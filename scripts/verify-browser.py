"""Real-Chrome smoke for browser_check (no model calls): positive, wrong text, overflow, external request.

Skips cleanly when Playwright or Chrome is missing, so it can sit in the extended suite.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "team"))
import browser_check  # noqa: E402

RESULTS = []


def check(ok, msg):
    RESULTS.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)


CALC = ('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<style>body{margin:0;font:16px sans-serif}input,button{font-size:16px}</style>'
        '<input id="qty" inputmode="numeric"><button id="calc" onclick="'
        "document.getElementById('result').textContent=String(Number(document.getElementById('qty').value)*2)"
        '">计算</button><span id="result"></span>')
STEPS = [{"fill": "qty", "value": "7"}, {"click": "calc"}, {"expect": "result", "text": "14"}]


def parts(html):
    return [{"files": {"index.html": html}}]


def main():
    # 1) 步骤校验不依赖浏览器，任何环境都先跑。
    bad = [
        ([dict(click="a[href]"), STEPS[-1]], "元素 id"),
        ([dict(eval="x")], "元素 id"),
        (STEPS * 7, "12"),
        ([STEPS[-1]], "至少一次"),
        (STEPS[:1], "expect"),
    ]
    for steps, want in bad:
        try:
            browser_check.validate(steps)
            check(False, f"步骤校验应拒绝 {want}")
        except ValueError as exc:
            check(want in str(exc), f"步骤校验拒绝：{want}")
    check(browser_check.validate(STEPS) == STEPS, "合法步骤原样通过")

    env = browser_check.preflight()
    if not env["ok"]:
        print("SKIP 未安装 Playwright 或 Chrome，跳过真实浏览器检查：" + env.get("reason", ""))
        print(f"{sum(1 for ok, _ in RESULTS if ok)}/{len(RESULTS)} 通过")
        return 0

    good = browser_check.check(parts(CALC), STEPS)
    check(good.get("ok") is True and [r["width"] for r in good.get("runs", [])] == [1280, 390]
          and all(len(r["passed"]) == 3 and not r["error"] for r in good["runs"]) and good.get("version"),
          "真实 Chrome：桌面 1280px 与窄屏 390px 各走完 3 步")

    wrong = browser_check.check(parts(CALC), [STEPS[0], STEPS[1], dict(expect="result", text="99")])
    check(wrong.get("ok") is False and "预期 99" in wrong.get("summary", "")
          and "实际 14" in wrong.get("summary", "") and len(wrong.get("runs", [])) == 1,
          "真实 Chrome：断言不符时给出实际文本并在第一个宽度停下：" + wrong.get("summary", ""))

    wide = CALC.replace("<style>", '<style>div.wide{width:1200px}</style><div class="wide">宽</div>')
    over = browser_check.check(parts(wide), STEPS)
    check(over.get("ok") is False and "横向溢出" in over.get("summary", ""),
          "真实 Chrome：页面横向溢出会判失败：" + over.get("summary", ""))

    leak = CALC.replace("</style>", '</style><script src="https://example.com/x.js"></script>')
    external = browser_check.check(parts(leak), STEPS)
    check(external.get("ok") is False
          and ("交付包之外的资源" in external.get("summary", "") or "控制台报错" in external.get("summary", ""))
          and "example.com" in external.get("summary", ""),
          "真实 Chrome：站外脚本被拦截并判失败：" + external.get("summary", ""))

    failed = [m for ok, m in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
