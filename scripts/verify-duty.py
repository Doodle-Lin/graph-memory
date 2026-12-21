"""Isolated local runner integration check. Uses only a Python echo stub."""
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import time

suite=runpy.run_path(str(Path(__file__).with_name("verify-team.py")))


def test(root):
    stub=root/"stub.py"
    stub.write_text('import json,sys\nctx=json.loads(sys.stdin.read().splitlines()[-1])\nprint(json.dumps(dict(text="ok")))\n',encoding="utf8")
    os.environ["GM_STAFF_TOOLS"]=json.dumps([dict(id="echo",label="Echo",hint="test",
        path=sys.executable,argv=[sys.executable,"-B",str(stub)])])
    team=root/"copy with spaces"/"team"
    shutil.copytree(suite["TEAM"],team,ignore=shutil.ignore_patterns("__pycache__"))
    front=suite["Front"](root/"data",team,team_only=True)
    def call(action,**params):
        return front.call("/staff/"+action,dict(project_id="personal",**params))
    def until(condition,description):
        for _ in range(90):
            b=call("state")
            if condition(b):
                print("PASS",description,flush=True)
                return b
            time.sleep(.6)
        raise AssertionError((description,b.get("duty"),b.get("warning"),
                              [p.read_text("utf8",errors="replace")[-600:] for p in root.rglob("runner-*.log")]))
    name=None
    try:
        room=Path(call("create")["entry"]).parent
        assert not call("hire",tool="echo",autoDuty=True,limit=0).get("hired")
        result=call("hire",tool="echo",autoDuty=True,limit=2)
        name=result["hired"]["name"]
        b=until(lambda b:name in b["residents"],"verified")
        assert "_duty" not in json.loads((room/"board.json").read_text("utf8"))
        call("mention",text="@"+name+" one")
        until(lambda b:b["tickets"][-1]["status"]=="done","completed")
        presence=room/"presence"/("member-"+name+".json")
        token=json.loads(presence.read_text("utf8"))["token"]
        starts=b["duty"][name]["starts"]
        with (team/"join.py").open("a",encoding="utf8") as f:
            f.write("\n# simulated update\n")
        b=until(lambda b:name in b["residents"] and b["probes"][name]["session"]!=token,"hot reload")
        assert b["duty"][name]["starts"]==starts and b["duty"][name]["used"]==1, (
            starts,b["duty"][name],[p.read_text("utf8",errors="replace")[-900:] for p in root.rglob("runner-*.log")])
        token=b["probes"][name]["session"]
        presence.unlink()
        b=until(lambda b:name in b["residents"] and b["probes"][name]["session"]!=token,"recovered")
        assert len(b["people"])==1 and b["duty"][name]["used"]==1
        call("mention",text="@"+name+" two")
        call("mention",text="@"+name+" three")
        b=until(lambda b:b["duty"][name]["state"]=="今日额度已用完" and name not in b["residents"],"budget stops")
        assert [t["status"] for t in b["tickets"]]==["done","done","pending"]
        front.stop()
        front=suite["Front"](root/"data",team,team_only=True)
        b=call("state")
        assert b["duty"][name]["used"]==2 and len(b["people"])==1
        print("PASS server restart preserves budget and identity",flush=True)
        call("duty",actor=name,enabled=True,limit=4)
        until(lambda b:b["tickets"][-1]["status"]=="done" and b["duty"][name]["used"]==3,"resume queue")
        call("duty",actor=name,enabled=False,limit=4)
        until(lambda b:not presence.exists() and not b["duty"][name]["enabled"],"stop")
        call("remove",actor=name)
        assert not call("state")["duty"]
        print("PASS remove")
    finally:
        try:
            if name and name in call("state").get("people",{}):
                call("remove",actor=name)
                time.sleep(4)
        finally:
            front.stop()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="gm-duty-") as tmp:
        test(Path(tmp))
