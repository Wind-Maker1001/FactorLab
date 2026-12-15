from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from importlib.util import find_spec

from test_collect_round import simulate, H, updates


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class Recovery(unittest.TestCase):
    def test_month_boundary_and_late_fill(self):
        m = 31*24*H
        a,b = m-2*H,m+2*H
        assets = {'AAA':0,'BBB':0}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            versions = []
            for replies,expected in [([[a,m+H],[a,a+H,m,m+H]],[('AAA',a,b),('BBB',a,b)]),
                                     ([[]],[('AAA',m-H,m+H)]),
                                     ([[m-H],[]],[('AAA',m-H,m+H),('AAA',m,m+H)]),
                                     ([[m]],[('AAA',m,m+H)]),([],[])]:
                r,calls = simulate(root,assets,a,b,replies)
                self.assertEqual(calls,expected)
                versions.append(r['version'])
                print(r['requests'],r['version'],r['outcomes'][0]['pending'])
            self.assertEqual(versions[3],versions[4])
            self.assertEqual(len(set(versions)),4)
            for version,n in zip(versions,[2,2,3,4,4]):
                facts = updates.published(root,'usdm',version,['AAA'],['1970-01','1970-02'])['facts']
                self.assertEqual(sum(f['field']=='close' for f in facts),n)
            chain = updates.verify_responses(root,'usdm',versions[-1])
            self.assertEqual(len(chain),6)
            self.assertTrue(all(e['pages'][0]['verified'] for e in chain))
