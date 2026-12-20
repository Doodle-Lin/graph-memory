"""Exercise real Git, synthetic archived repairs and trusted unittest fixtures."""
import json
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parent/"team"))
import repair_tree as r


def rejects(fn, message):
    try:
        fn()
    except ValueError as exc:
        assert message in str(exc), str(exc)
        print("PASS",message,flush=True)
        return
    raise AssertionError(message)


def exercise(tmp):
    board=r.staff.create("personal",tmp)
    room=r.staff.room(board)

    def archive(actor,files,**attrs):
        uid=uuid.uuid4().hex
        release="2026-01-01-"+actor+"-"+uid
        dest=room/"results"/release
        dest.mkdir()
        for name,text in files.items():
            (dest/name).write_text(text,"utf8",newline="")
        t=dict(id=uid,actor=actor,parent="",kind="work",status="accepted",release=release,
               artifacts=r.evidence.inspect(room,uid,base=dest)[1],**attrs)
        board["tickets"].append(t)
        return uid

    original={"demo.py":"def value():\n    return 1\n"}
    source=archive("Author",original)
    verified=archive("Verifier",{"verification.md":"confirmed"},sourceWork=source,outcome="confirmed")
    files=r.staff.repaired_files(original,{"repair.md":"change value","repair.json":json.dumps(
        [dict(file="demo.py",old="return 1",new="return 2")])})
    uid=archive("Maker",files,sourceWork=source,repairOf=verified)
    rejects(lambda:r.approved(board,uid),"非作者复核")
    board["tickets"].append(dict(id=uuid.uuid4().hex,parent=uid,kind="review",
                                 actor="Lead",status="done",verdict="pass"))
    for name in ("../demo.py",".git/config","dir/.task-center/file","C:/demo.py"):
        rejects(lambda:r.target(tmp,name),"路径")
    repo=tmp/"trusted repo"
    repo.mkdir()
    test=repo/"test_demo.py"
    for text in ("","import unittest\nclass T(unittest.TestCase):\n def test_fail(self): self.fail()",
                 "import unittest\nclass T(unittest.TestCase):\n @unittest.skip('skip')\n def test_none(self): pass"):
        test.write_text(text,"utf8")
        rejects(lambda:r.run_tests(repo),"测试失败")
    test.write_text("import unittest, demo\nclass T(unittest.TestCase):\n"
                    " def test_value(self): self.assertEqual(demo.value(),2)\n","utf8")
    demo=repo/"demo.py"
    demo.write_bytes(original["demo.py"].encode())
    r.git(repo,"init","-q")
    def commit():
        r.git(repo,"add","demo.py","test_demo.py")
        r.git(repo,"-c","user.name=Test","-c","user.email=test@example.invalid","commit","-qm","fixture")
    commit()
    demo.write_text("other version","utf8")
    rejects(lambda:r.prepare(board,uid,repo),"不一致")
    assert not (repo/".task-center").exists()
    demo.write_bytes(original["demo.py"].encode())
    base=r.git(repo,"rev-parse","HEAD")
    info=r.prepare(board,uid,repo,True)
    assert info["tests"]==1 and info["files"]==["demo.py"]
    assert r.git(repo,"rev-parse","HEAD")==base and not r.git(repo,"status","--porcelain")
    assert demo.read_text("utf8")==original["demo.py"]
    assert r.git(info["path"],"show",":demo.py")==files["demo.py"].rstrip()
    print("PASS staged repair and unchanged primary checkout",flush=True)
    with test.open("a",encoding="utf8") as f:
        f.write(" def test_write(self):\n  from pathlib import Path\n  Path('demo.py').write_text('oops')\n")
    commit()
    other=archive("Maker",files,sourceWork=source,repairOf=verified)
    board["tickets"].append(dict(id=uuid.uuid4().hex,parent=other,kind="review",
                                 actor="Lead",status="done",verdict="pass"))
    rejects(lambda:r.prepare(board,other,repo,True),"验证期间发生变化")
    assert demo.read_text("utf8")==original["demo.py"]


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="team-repair-") as tmp:
        exercise(Path(tmp))
