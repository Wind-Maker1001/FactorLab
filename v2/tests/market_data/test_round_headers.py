from tempfile import TemporaryDirectory
import unittest
from test_market_round import B,F,O,H,DAY,bar,funding,daily,run_round


class Headers(unittest.TestCase):
    def test_round_headers(self):
        for task,success in [(B|dict(end=H),bar(0)),(F,funding(99)),
                             (O|dict(end='1970-01-02'),(200,daily('1970-01-01')))]:
            with self.subTest(stream=task['stream']), TemporaryDirectory() as root:
                def collect(response):
                    replies=iter([response])
                    return run_round(root,tasks=[task,B],cutoff=2*DAY,clock=lambda:3*DAY,
                                     transport=lambda *_:next(replies))
                for status in (418,429):
                    pair=(status,b'[]')
                    base=collect(pair)
                    self.assertEqual(base['unattempted'],[B])
                    self.assertEqual(base['outcomes'][0]['status'],'rate_limited')
                    self.assertIsNone(base['version'])
                    self.assertNotIn('retry_after',base['outcomes'][0])
                    self.assertEqual(collect((*pair,{'Other':'ignored'})),base)
                    for key,value in [('retry-after','00120'),('ReTry-AfTeR','Sun, 04 Jan 1970 00:02:00 GMT'),
                                      ('Retry-After','  unknown  ')]:
                        got=collect((*pair,{key:value,'Other':'ignored'}))
                        self.assertEqual(got['outcomes'][0].pop('retry_after'),value)
                        self.assertEqual(got,base)
                headers={'Retry-After':'999'}
                for response,expected in [((503,b'',headers),'http_error'),((*success,headers),'incremental_pass' if task==F else 'complete')]:
                    result=run_round(root,tasks=[task],cutoff=2*DAY,clock=lambda:3*DAY,transport=lambda *_:response)
                    self.assertEqual(result['outcomes'][0]['status'],expected)
                    self.assertNotIn('retry_after',result['outcomes'][0])
