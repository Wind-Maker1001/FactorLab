from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from test_market_round import B,F,O,H,DAY,bar,funding,daily,run_round


class Response(tuple):
    def __new__(cls,status,value):
        obj=super().__new__(cls,(status,b'[]'))
        obj.headers={} if value is None else {'Retry-After':value}
        return obj


class RetryAfter(unittest.TestCase):
    def test_stop_and_explicit_resume(self):
        archive=(200,daily('1970-01-01'))
        for task,success in [(B|dict(end=H),bar(0)),(F,funding(99)),(O|dict(end='1970-01-02'),archive)]:
            for status in (418,429):
                baseline=None
                for value in (None,'120','Sun, 04 Jan 1970 00:02:00 GMT'):
                    with self.subTest(stream=task['stream'],status=status,value=value), TemporaryDirectory() as tmp:
                        root=Path(tmp)
                        prefix=B|dict(asset='PREUSDT',end=H)
                        suffix=B|dict(asset='TAILUSDT',end=H)
                        calls=[]
                        def collect(*responses):
                            seq=iter(responses)
                            def send(method,url):
                                calls.append(url)
                                return next(seq)
                            return run_round(root,tasks=[prefix,task,suffix],cutoff=2*DAY,transport=send,clock=lambda:3*DAY)
                        stopped=collect(bar(0),Response(status,value))
                        first,blocked=stopped['outcomes']
                        self.assertEqual((blocked['status'],blocked['http_status']),('rate_limited',status))
                        self.assertEqual(stopped['unattempted'],[suffix])
                        self.assertEqual(stopped['requests'],2)
                        self.assertEqual(stopped['version'],first['version'])
                        if baseline is None: baseline=stopped
                        self.assertEqual(stopped,baseline)
                        resumed=collect(success,bar(0))
                        self.assertEqual(resumed['requests'],2)
                        self.assertEqual(calls[1],calls[2])
                        self.assertEqual([o['requests'] for o in resumed['outcomes']],[0,1,1])
                        self.assertNotEqual(resumed['outcomes'][1]['version'],first['version'])
                        self.assertEqual(resumed['outcomes'][1]['status'],'incremental_pass' if task==F else 'complete')

    def test_three_item_transport(self):
        for task in (B,F,O):
            with self.subTest(stream=task['stream']), TemporaryDirectory() as tmp:
                result=run_round(Path(tmp),tasks=[task],cutoff=2*DAY,clock=lambda:3*DAY,
                                 transport=lambda *_:(429,b'[]',{'Retry-After':'120'}))
                self.assertEqual(result['outcomes'][0]['retry_after'],'120')
                self.assertIsNone(result['version'])
