import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

TOOLS = Path(__file__).resolve().parents[2]/'tools'
sys.path.insert(0, str(TOOLS))
from soak_summary import summarize

_CHILD = '''
import asyncio,json,os,sys
from pathlib import Path
sys.path[:0] = json.load(sys.stdin)
import host_soak as h, simulation_backup as b
root = Path(sys.argv[1]); action = sys.argv[2]; index = int(sys.argv[3])
clock = 0.
async def until(t):
    global clock
    clock = max(t,clock)
copy, check = b.backup_open_observation, b.verify_open_observation
def save(source,target,portfolios):
    global clock
    if action == 'before' and target.name == str(index):os._exit(73)
    copy(source,target,portfolios)
    clock += .5
    if action == 'after' and target.name == str(index):os._exit(73)
def verify(source,target,portfolios):
    global clock
    check(source,target,portfolios)
    clock += 4
    if action == 'again':os._exit(73)
b.backup_open_observation = save
b.verify_open_observation = verify
asyncio.run(h.run(root, 8, recover_every=4, backup_every=3, resource_every=2,
                  restart=root.exists(), clock=lambda:clock, until=until))
'''


class BackupReplay(TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))

    def child(self, root, action, index=2):
        result = subprocess.run([sys.executable,'-IBS','-c',_CHILD,root,action,str(index)],
                                text=True,input=json.dumps(sys.path),capture_output=True,timeout=20)
        self.assertEqual(result.returncode, 0 if action=='finish' else 73, result.stderr)

    def test_replay(self):
        for action,index in [('before',2),('after',2),('after',5)]:
            with self.subTest(action=action,index=index):
                root = self.tmp/f'{action}{index}'
                self.child(root,action,index)
                if action=='after':self.child(root,'again',index)
                self.child(root,'finish')
                result = summarize(root)
                stats = result['backups']
                self.assertEqual((stats['saved'],stats['failed']), (2,0))
                self.assertEqual(result['timed_samples'],7)
                self.assertEqual(result['scheduled_to_completion_p99_seconds'],.5)
                self.assertEqual(result['missed'],0)
                self.assertEqual(stats['seconds'],.5 if action=='after' else 1.)
                if action=='after':
                    self.assertEqual(stats['reused'],1)
                    self.assertEqual(stats['verification_seconds'],4)
                    row = next(r for r in map(json.loads,(root/'samples.jsonl').read_text().splitlines())
                               if r['kind']=='sample' and r['index']==index)
                    self.assertNotIn('seconds',row['backup'])
                size = sum(f.stat().st_size for f in (root/'backups').glob('*/*'))
                closed = result['resource_segments'][-1]['after_close']
                self.assertEqual(stats['bytes'],size)
                self.assertEqual(closed['backup_bytes'],size)
                self.assertEqual(closed['observed_storage_bytes'],size+sum(f.stat().st_size for f in root.iterdir()
                                 if f.name.endswith(('.sqlite','.jsonl'))))

    def test_conflicts(self):
        seed = self.tmp/'seed'
        self.child(seed,'after')
        for case in ('identity','point','config','schedule','hash','missing','broken'):
            with self.subTest(case=case):
                root = shutil.copytree(seed,self.tmp/case)
                target = root/'backups'/'2'
                path = target/'manifest.json'
                m = json.loads(path.read_text())
                if case=='identity':m['points']['stock']['simulation_id']='other'
                if case=='point':m['points']['perp']['cursor']+=1
                if case=='config':m['config']['stock']['cash']='20'
                if case=='schedule':m['schedule']['origin_utc']+=1
                if case=='hash':m['sha256']['stock-pool.sqlite']='wrong'
                if case=='missing':(target/'perp-market.sqlite').unlink()
                path.write_text('{' if case=='broken' else json.dumps(m))
                before = {f.name:f.read_bytes() for f in target.iterdir()}
                self.child(root,'finish')
                self.assertEqual(before,{f.name:f.read_bytes() for f in target.iterdir()})
                stats = summarize(root)['backups']
                self.assertEqual((stats['failed'],stats['saved']),(1,1))
