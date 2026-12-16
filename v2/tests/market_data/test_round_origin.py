import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect_round
import market_round
from test_market_round import B,F,O,H,DAY,bar,funding,daily,run_round


def current(root):
    path=root/'current.json'
    return json.loads(path.read_bytes())['receipt']['version'] if path.exists() else None


class Origin(unittest.TestCase):
    def setUp(self):
        self.publications=0
        self.root=Path(self.enterContext(TemporaryDirectory()))

    def publish(self):
        self.publications+=1
        self.expected=current(self.root)
        subprocess.run([sys.executable,'-IB','-c','''import sys
from pathlib import Path
sys.path[:0]=[sys.argv[1],str(Path(sys.argv[1]).resolve().parents[1]/'tools')]
from test_market_round import B,H,bar,run_round
run_round(sys.argv[2],tasks=[dict(B,asset=sys.argv[3],end=H)],cutoff=H,clock=lambda:3*H,transport=lambda *_:bar(0))
''',str(Path(__file__).parent),str(self.root),'OTHER'+str(self.publications)],check=True)
        self.assertNotEqual(current(self.root),self.expected)

    def invoke(self,task,send,direct=False):
        opts=dict(root=self.root,cutoff=2*DAY,clock=lambda:3*DAY,transport=send)
        if direct:
            return collect_round.collect_round(**opts,assets={task['asset']:0},start=0,end=task['end'])
        return run_round(**opts,tasks=[task])

    def check(self,result):
        self.assertEqual(result['version'],self.expected)
        self.assertEqual(result['outcomes'][0]['version'],self.expected)

    def test_after_success(self):
        for module,name,task,response in [(collect_round,'collect',dict(B,end=H),bar(0)),
                                          (market_round,'collect_funding',F,funding(99))]:
            with self.subTest(name=name),TemporaryDirectory() as tmp:
                self.root=Path(tmp)
                original=getattr(module,name)
                def interleave(*a,**kw):
                    result=original(*a,**kw)
                    self.publish()
                    return result
                with patch.object(module,name,interleave):
                    self.check(self.invoke(task,lambda *_:response,module is collect_round))

    def test_partial_or_zero(self):
        for task,page,error,direct in [(B,bar(0),429,True),(B,bar(0),None,False),
                                       (F,funding(0),503,False),(O,(200,daily('1970-01-01')),None,False),
                                       (F,None,429,False),(B,None,None,True)]:
            with self.subTest(stream=task['stream'],error=error,direct=direct),TemporaryDirectory() as tmp:
                self.root=Path(tmp)
                pages=iter([page])
                def send(*_):
                    first=next(pages,None)
                    if first:return first
                    self.publish()
                    if error:return error,b''
                    raise ConnectionError
                result=self.invoke(task,send,direct)
                self.assertEqual(result['requests'],1+int(page is not None))
                self.check(result)

    def test_unchanged(self):
        task=dict(B,end=H)
        seed=self.invoke(task,lambda *_:bar(0))['version']
        original=market_round.collect_round
        def interleave(**kw):
            result=original(**kw)
            self.publish()
            return result
        with patch.object(market_round,'collect_round',interleave):
            result=self.invoke(task,self.fail)
        self.assertEqual(result['requests'],0)
        self.assertEqual(self.expected,seed)
        self.check(result)

    def test_existing_parent_and_duplicate(self):
        seed=self.invoke(F,lambda *_:funding(99))['version']
        for duplicate in (False,True):
            with self.subTest(duplicate=duplicate):
                original=market_round.collect_funding
                def interleave(**kw):
                    try:
                        return original(**kw)
                    finally:
                        self.publish()
                with patch.object(market_round,'collect_funding',interleave):
                    result=self.invoke(dict(F,overlap_ms=None),lambda *_:funding(99) if duplicate else (429,b''))
                self.assertEqual(self.expected,seed)
                self.check(result)
                seed=current(self.root)
