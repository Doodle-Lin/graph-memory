"""From a registered working directory, read progress or record a non-authoritative handoff."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import sys


def default_data_dir():
    if sys.platform == "darwin":
        base = Path.home()/"Library/Application Support"
    elif os.name == "nt":
        base = Path(os.environ["LOCALAPPDATA"])
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    return base/"GraphMemory/workspace-v1"


def send(data, body):
    # Do not use environment proxies, redirects, an agent-supplied URL, or project configuration.
    info = json.loads((data/"roundtable/ui.json").read_text(encoding="utf-8-sig"))
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/", info.get("url", ""))
    if not match:
        raise ValueError("本机工作台地址无效，请重新打开工作台")
    client = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=12)
    try:
        action = "projectUpdate" if body.get("summary") else "projectStatus"
        client.request("POST", "/staff/"+action, json.dumps(body).encode(),
                       {"Origin": info["url"].rstrip("/"), "Content-Type": "application/json"})
        response = client.getresponse()
        result = json.loads(response.read())
        if response.status != 200:
            raise ValueError(result.get("error", "同步失败"))
        return result
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description="在项目目录或子目录查看进度。带 --summary 记录进展，不会触发派工、执行或验收。")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument("--project", help="指定预期项目，不匹配时拒绝同步")
    parser.add_argument("--actor", default="外部 Agent", help="持续使用同一名称，后续更新会替代上次阻碍")
    parser.add_argument("--summary", help="实际做了什么（不要包含敏感信息）")
    parser.add_argument("--next", default="", help="下一步")
    parser.add_argument("--blocker", default="", help="当前阻碍")
    parser.add_argument("--done", action="store_true", help="结束本人的跟进，不改变团队验收状态")
    parser.add_argument("--event-id", help="重试时使用相同编号，避免重复记录")
    args = parser.parse_args()
    if not (args.summary or "").strip() and (args.summary is not None or args.next or args.blocker or args.done or args.event_id):
        parser.error("记录进度请填写 --summary")
    try:
        body = dict(project_id="personal", cwd=str(Path.cwd()), key=args.project, actor=args.actor,
                    summary=args.summary, next=args.next, blocker=args.blocker, done=args.done)
        if args.event_id:
            body["eventId"] = args.event_id
        result = send(args.data_dir.expanduser(), body)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, http.client.HTTPException, json.JSONDecodeError):
        print("未能连接本机工作台，请先启动并确认数据目录正确；重试上报请沿用 --event-id。", file=sys.stderr)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
    return 1


if __name__ == "__main__":
    # Agent 管道稳定使用 UTF-8，和系统区域设置无关。
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
