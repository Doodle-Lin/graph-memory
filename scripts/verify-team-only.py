"""Exercise the standalone server with two, then six isolated local runners."""
import base64
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from ui_harness import find_chrome

suite = runpy.run_path(str(Path(__file__).with_name('verify-team.py')))

SITE = {'index.html':'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="style.css"><script src="data.js"></script><script defer src="view.js"></script><body></body>',
             'style.css':'body { color: teal }','data.js':'window.titleText="示例";',
             'view.js':'document.body.textContent=window.titleText+" / "+getComputedStyle(document.body).color;', 'README.md':'解压后检查 site/index.html。'}

STUB = r'''
import json, sys, time
from pathlib import Path
ctx = json.loads(sys.stdin.read().splitlines()[-1])
kind = ctx['current']['kind']
if ctx['current']['goal']=='分组核对后汇总':
    if kind=='plan':
        x,y,z=ctx['fileDelivery']['idle'][:3]
        if 'lastRejection' in ctx:
            assert '同一份分工' in ctx['lastRejection']
            needs=[x,y]
        else:
            needs=['未分工的人']
        part=dict(criteria=['金额与明细一致'],deliverable='files')
        result=dict(text='按组复算，再汇总两张表',assignments={
            z:dict(part,job='合计.csv',dependsOn=needs),x:dict(part,job='甲.csv'),y:dict(part,job='乙.csv')})
    elif kind in ('work','review'):
        name=ctx['current']['text']
        if name=='合计.csv':
            parts=ctx['upstream']
            assert [a['job'] for a in parts]==['甲.csv','乙.csv'] and all(a['review'] for a in parts)
            amount=sum(int(a['files'][a['job']].splitlines()[1]) for a in parts)
        else:
            assert not ctx.get('upstream')
            amount={'甲.csv':13,'乙.csv':29}[name]
        files={name:'amount\n%d\n'%amount}
        if kind=='work':
            result=dict(text='提交明细，不在总结内列出金额',files=files)
        else:
            assert ctx['files']==files and ctx['current']['author']!=ctx['current']['actor']
            result=dict(text='已读表复算',verdict='pass',proof=['核对行金额'])
    else:
        assert kind=='final' and ctx['components'][0]['files']=={'合计.csv':'amount\n42\n'}
        result=dict(text='逐表核对',verdict='pass',proof=['13+29=42','13','29'],usage='查看合计.csv',limits='本例')
    print(json.dumps(result))
    sys.exit(0)
if ctx['current']['goal'].startswith('交付原创网页示例'):
    discuss='先讨论' in ctx['current']['goal']
    sources=TEST_SITE
    broken='错路径' in ctx['current']['goal']
    if broken and kind in ('work','review') and ctx['current']['attempt']==1:
        sources['index.html']=sources['index.html'].replace('view.js','old-view.js')
    if kind=='work' and ctx['current'].get('revisionOf'):
        assert broken and 'old-view.js' in ctx['files']['index.html'] and 'view.js' in ctx['current']['feedback']
    if kind=='plan' and discuss:
        result=dict(text='确认文件边界',discuss=True)
    elif kind=='opinion':
        result=dict(text='使用 window.titleText')
    elif kind in ('plan','summary'):
        assert not ctx['inputs'] and all(not any(c.values()) for c in ctx['capabilities'].values())
        delivery=ctx['fileDelivery']
        assert delivery['requires']==[] and len(delivery['idle'])==5
        result=dict(text='独立文件，接口为 window.titleText',parallel=not discuss,assignments={
            worker:dict(job=name,criteria=['按约定交付 '+name],deliverable=delivery['deliverable'],requires=[])
            for worker,name in zip(delivery['idle'],sources)})
    elif kind=='work':
        name=ctx['current']['text']
        folder=Path(__file__).parent/('broken' if broken else 'discussion' if discuss else 'direct')
        folder.mkdir(exist_ok=True)
        (folder/(name+'.started')).touch()
        # 任何一人都必须等到其余四人实际进入工具；串行调度不能通过。
        deadline=time.monotonic()+15
        while len(list(folder.glob('*.started')))<5:
            assert time.monotonic()<deadline
            time.sleep(.1)
        result=dict(text='完整文件',files={name:sources[name]})
    elif kind=='review':
        assert ctx['files']=={ctx['current']['text']:sources[ctx['current']['text']]}
        result=dict(text='核对文件内容',verdict='pass',proof=[ctx['current']['text']])
    else:
        assert ctx['current']['webCheck']['ok']
        assert kind=='final' and {k:v for c in ctx['components'] for k,v in c['files'].items()}==sources
        result=dict(text='文件齐全',verdict='pass',proof=[c['job'] for c in ctx['components']],
                    usage='检查 site/index.html',limits='未运行')
    print(json.dumps(result))
    sys.exit(0)
changed = '增加币种' in ctx['current']['goal']
if changed:
    assert '核对附件三笔费用' in ctx['current']['goal']
    assert ctx['inputs']['amounts.txt'] == '326\n480\n95'
    assert ctx['inputs']['币种.txt'] == 'CNY'
    assert ctx['inputs']['上版2-total.csv'] == 'total\n901\n'
if kind == 'plan':
    worker = next(n for n in ctx['people'] if n != ctx['lead'])
    job = dict(job='核对三笔费用', criteria=['合计 901 元'], deliverable='files')
    result = dict(text='请核算并交付 CSV', assignments={worker:job})
elif kind == 'work':
    items = [int(s) for s in ctx['inputs']['amounts.txt'].splitlines()]
    csv = 'total,currency\n%d,CNY\n' if changed else 'total\n%d\n'
    result = dict(text='三笔合计', files={'total.csv':csv % sum(items)})
else:
    assert kind in ('review', 'final')
    files = ctx['files'] if kind == 'review' else ctx['components'][0]['files']
    assert files['total.csv'] == ('total,currency\n901,CNY\n' if changed else 'total\n901\n')
    result = dict(text='核对通过', verdict='pass', proof=['326 + 480 + 95 = 901'])
    if kind == 'final':
        result.update(usage='打开 total.csv', limits='仅核对提供的三笔费用')
print(json.dumps(result))
'''


def check_fixture(root, z):
    # Only the five exact, locally authored fixture files may enter the browser profile's test site.
    prefix='deliverables/site/'
    assert len([n for n in z.namelist() if n.startswith(prefix)])==len(SITE)
    site=root/'site'
    site.mkdir()
    for name, text in SITE.items():
        data=z.read(prefix+name)
        if data != text.encode('utf-8'):
            raise AssertionError('非预期的网页样例：'+name)
        (site/name).write_bytes(data)
    chrome=find_chrome()
    if not chrome:
        print('SKIP 未安装 Chrome，未运行样例网页')
        return
    dom=subprocess.check_output([chrome,'--headless=new','--no-first-run','--disable-background-networking',
        '--user-data-dir='+str(root/'browser'), '--dump-dom',(site/'index.html').as_uri()],
        timeout=20,stderr=subprocess.DEVNULL).decode()
    assert '<body>示例 / rgb(0, 128, 128)</body>' in dom, dom
    print('PASS Chrome 实际打开修正后的测试包，脚本数据、渲染与 CSS 计算颜色均正确')


def verify(root):
    stub = root / 'fake tool.py'
    stub.write_text(STUB.replace('TEST_SITE',repr(SITE)), encoding='utf8')
    os.environ['GM_STAFF_TOOLS'] = json.dumps([dict(id='stub', label='测试', path=sys.executable,
                                                   argv=[sys.executable, '-B', str(stub)])])
    data = root / '团队 data'
    server = suite['Front'](data, team_only=True)

    def call(action, **body):
        result = server.call('/staff/' + action, dict(project_id='personal', **body))
        assert 'error' not in result, result
        return result

    def wait_for(predicate):
        for _ in range(100):
            b = call('state')
            if predicate(b):
                return b
            if any(t['status'] == 'blocked' for t in b['tickets']):
                break
            time.sleep(.6)
        raise AssertionError((b['tickets'], b['warning'], b['duty']))

    try:
        with urllib.request.urlopen(server.base, timeout=5) as page:
            html = page.read().decode()
        assert 'class="team-only"' in html and '__WORKSPACE__' not in html
        assert not (data / 'service.json').exists() and call('state') == {}
        assert 'error' in server.call('/staff/create', dict(project_id='other'))
        assert 'error' in server.call('/api/v2/projects')
        again = subprocess.check_output([sys.executable, '-B', str(suite['TEAM'] / 'server.py'),
                                         '--team-only', '--data-dir', str(data), '--no-browser'], timeout=10)
        assert again.decode().strip() == server.base
        print('PASS 独立首页、项目隔离、单实例复用', flush=True)
        assert call('create')['proactiveEnabled'] is False
        quick = dict(project_id='personal', tool='stub', count=2, limit=8)
        for invalid in (dict(count=1), dict(count=2.0), dict(limit=0), dict(limit=True),
                        dict(limit=801), dict(tool='unknown')):
            assert 'error' in server.call('/staff/quickTeam', quick | invalid)
        call('toggle')
        assert 'error' in server.call('/staff/quickTeam', quick)
        assert not call('toggle')['people']
        call('quickTeam', tool='stub', count=2, limit=8)
        assert 'error' in server.call('/staff/quickTeam', quick)
        ready = wait_for(lambda b: len(b['residents']) == 2)
        assert len(ready['people']) == 2 and not ready['tickets']
        assert set(ready['duty']) == set(ready['people'])
        assert all(d['used'] == 0 and d['limit'] == 8 for d in ready['duty'].values())
        print('PASS 快速组队校验、重复提交保护、两位模拟成员常驻且未调用模型', flush=True)
        plan = call('plan', text='核对附件三笔费用，交付合计 CSV', managed=True,
                    inputs={'amounts.txt':'326\n480\n95'})['goals'][0]
        assert 'error' in server.call('/staff/goalPackage', dict(project_id='personal', id=plan['id']))
        board = wait_for(lambda b: b['goals'][0]['stage'] == '已交付')
        assert [t['kind'] for t in board['tickets']] == ['plan', 'work', 'review', 'final']
        assert board['tickets'][1]['actor'] != board['tickets'][2]['actor']
        work_id = board['tickets'][1]['id']
        preview = call('preview', id=work_id, name='total.csv')
        assert preview['text'] == 'total\n901\n'
        assert preview['table'] == dict(header=['total'], rows=[['901']], totalRows=1, totalColumns=1)
        assert 'error' in server.call('/staff/preview', dict(project_id='personal', id=work_id, name='other.csv'))
        assert 'error' in server.call('/staff/sitePackage', dict(project_id='personal',id=plan['id']))
        package = call('goalPackage', id=plan['id'])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(package['b64']))) as z:
            csv = [n for n in z.namelist() if n.endswith('/total.csv')]
            assert len(csv) == 1 and z.read(csv[0]) == b'total\n901\n'
            assert '打开 total.csv' in z.read('deliverables/README.md').decode()
        print('PASS 附件 → 分工 → 执行 → 非作者复核 → 总验收 → 预览 CSV → 下载并核对 ZIP')
        info = call('revisionInfo', id=plan['id'])
        keys = [f['key'] for f in info['files']]
        assert keys == ['amounts.txt', '上版2-total.csv'] and all('text' not in f for f in info['files'])
        data_in = dict(text='增加币种', managed=True, basedOn=plan['id'], keep=keys, inputs={'币种.txt':'CNY'})
        for change in [dict(keep=['other']), dict(keep=keys*2), dict(managed=False),
                       dict(inputs={'amounts.txt':'new'}), dict(inputs={'large.txt':'x'*120000})]:
            assert 'error' in server.call('/staff/plan', dict(project_id='personal', **(data_in | change)))
        assert len(call('state')['tickets']) == 4
        revised = call('plan', **data_in)['goals'][0]
        assert revised['basedOn'] == plan['id'] and revised['title'] == '增加币种'
        assert 'error' in server.call('/staff/revisionInfo', dict(project_id='personal', id=revised['id']))
        updated = wait_for(lambda b: b['goals'][0]['stage'] == '已交付')
        assert len(updated['tickets']) == 8 and len(updated['goals']) == 2
        assert updated['tickets'][5]['actor'] != updated['tickets'][6]['actor']
        assert call('goalPackage', id=plan['id']) == package
        new_zip = call('goalPackage', id=revised['id'])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(new_zip['b64']))) as z:
            reports = [n for n in z.namelist() if n.endswith('/total.csv')]
            assert len(reports) == 1 and z.read(reports[0]) == b'total,currency\n901,CNY\n'
        again = call('revisionInfo', id=revised['id'])
        assert sorted(f['name'] for f in again['files']) == ['amounts.txt','total.csv','币种.txt']
        print('PASS 继续修改 → 沿用原始附件、上版成果和新资料 → 重新验收 → 新旧交付包独立，不累积历史副本')
        for invalid in (dict(target=7,count=5),dict(target=6,count=3),dict(target=6.0,count=4)):
            assert 'error' in server.call('/staff/quickTeam', quick | invalid)
        call('quickTeam',tool='stub',target=6,count=4,limit=8)
        before=wait_for(lambda b: len(b['residents'])==6)
        start=time.monotonic()
        uid=call('plan',text='交付原创网页示例',managed=True)['goals'][0]['id']
        after=wait_for(lambda b: b['goals'][0]['stage']=='已交付')
        direct=time.monotonic()-start
        rows=after['tickets'][8:]
        assert [t['kind'] for t in rows]==['plan']+['work']*5+['review']*5+['final']
        assert len({t['actor'] for t in rows if t['kind']=='review'})==5
        assert all(t['actor']!=t['reviewer'] for t in rows if t['kind']=='work')
        assert all(rec['used']-before['duty'][n]['used']==2 for n,rec in after['duty'].items())
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(call('goalPackage',id=uid)['b64']))) as z:
            assert b'view.js' in z.read('deliverables/site/index.html')
            assert b'window.titleText' in z.read('deliverables/site/view.js')
            assert len([n for n in z.namelist() if '/site/' in n])==5
            notes=z.read('deliverables/README.md').decode()
            assert '仅对话' not in notes and '仍可提交文件' in notes
        site=call('sitePackage',id=uid)
        assert site['name']=='网页成品-'+uid[:10]+'.zip'
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(site['b64']))) as z:
            assert sorted(z.namelist())==sorted('site/'+name for name in SITE)
            assert all(z.read('site/'+name)==text.encode() for name,text in SITE.items())
        assert call('sitePackage',id=uid)==site
        archive=next(data.rglob(uid+'/deliverables.zip'))
        original=archive.read_bytes()
        try:
            archive.write_bytes(original+b'!')
            assert '已被替换' in server.call('/staff/sitePackage',dict(project_id='personal',id=uid))['error']
        finally:
            archive.write_bytes(original)
        print('PASS 网页成品只有一套文件，重复下载一致，拒绝非网页与被替换的交付包')
        print('PASS 6 名模拟成员无本机权限、无附件 → 5 个工具同时执行 → 5 人轮转复核 → 总验收、网页合包；共 12 次调用')
        call('duty',actor=after['lead'],enabled=True,limit=12)
        start=time.monotonic()
        call('plan',text='交付原创网页示例，先讨论',managed=True)
        discussed=wait_for(lambda b: b['goals'][0]['stage']=='已交付')
        elapsed=time.monotonic()-start
        calls=sum(rec['used']-after['duty'][n]['used'] for n,rec in discussed['duty'].items())
        assert calls==19 and sum(t['kind']=='opinion' for t in discussed['tickets'])==6
        print(f'PASS 同任务模拟对照：全员讨论 19 次 / {elapsed:.1f}s，直接并行 12 次 / {direct:.1f}s（时间仅含本地模拟及调度）')
        for actor in discussed['people']:
            call('duty',actor=actor,enabled=True,limit=20)
        broken=call('plan',text='交付原创网页示例，首轮故意错路径',managed=True)['goals'][0]['id']
        fixed=wait_for(lambda b: b['goals'][0]['stage']=='已交付')
        calls=sum(rec['used']-discussed['duty'][n]['used'] for n,rec in fixed['duty'].items())
        rows=fixed['tickets'][len(discussed['tickets']):]
        auto,revision,review,final=rows[-4:]
        assert calls==14 and auto['webAuto'] and revision['text']=='index.html' and revision['attempt']==2
        assert review['actor']!=revision['actor'] and [r['ok'] for r in final['webHistory']]==[False, True]
        print('PASS 5 个分项先各自通过，系统发现错误后仅修正入口并复核，比一次通过多 2 次模拟调用')
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(call('goalPackage',id=broken)['b64']))) as z:
            check_fixture(root, z)
        for actor in fixed['people']:
            call('duty',actor=actor,enabled=True,limit=30)
        uid=call('plan',text='分组核对后汇总',managed=True)['goals'][0]['id']
        staged=wait_for(lambda b: b['goals'][0]['stage']=='已交付')
        rows=staged['tickets'][len(fixed['tickets']):]
        assert [t['kind'] for t in rows]==['plan']+['work']*3+['review']*3+['final']
        assert rows[1]['upstreamIds']==[rows[2]['id'],rows[3]['id']]
        assert sum(rec['used']-fixed['duty'][n]['used'] for n,rec in staged['duty'].items())==9
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(call('goalPackage',id=uid)['b64']))) as z:
            manifest=json.loads(z.read('deliverables/manifest.json'))
            assert manifest['assignments'][0]['upstream_ids']==rows[1]['upstreamIds']
            assert z.read(next(n for n in z.namelist() if n.endswith('/合计.csv')))==b'amount\n42\n'
        print('PASS 规划拒收一次后获得原因并纠正 → 两项独立复核 → 汇总人和复核人读取两份真实 CSV → 交付 42，含来源清单')
    finally:
        try:
            for name in call('state').get('people', {}):
                call('remove', actor=name)
            if list(data.rglob('runner-*.log')):
                time.sleep(4)  # let the polling workers observe offboarding before cleanup
        finally:
            server.stop()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='gm-team-only-') as folder:
        verify(Path(folder))
