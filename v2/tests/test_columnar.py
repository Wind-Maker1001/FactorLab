from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fl2.columnar import publish, read


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class Columnar(unittest.TestCase):
    def test_schema_units(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'daily.parquet'
            def put(parent, unit, price, note, time=1):
                metadata = {'producer':note}
                if unit is not None:
                    metadata['unit:price'] = unit
                pq.write_table(pa.table({'time':[time],'price':[price]},metadata=metadata),path)
                return publish(root,'daily',parent,path,keys=['time'],width=10,acquired_at=1)
            for i,(old,new) in enumerate([(None,'CNY'),('CNY',None),('CNY','fen')]):
                root = Path(tmp)/str(i)
                version = put(None,old,2,'a')
                for price,time in [(2,1),(200,1),(200,11)]:
                    with self.assertRaisesRegex(ValueError,'changed columnar units'):
                        put(version,new,price,'b',time)
                self.assertEqual(put(version,old,2,'b'),version)
                revised = put(version,old,3,'b')
                self.assertEqual(next(read(root,'daily',revised,1,2))['price'][0].as_py(),3)
                self.assertEqual(next(read(root,'daily',version,1,2))['price'][0].as_py(),2)

    def test_overlap(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'store'
            path = Path(tmp) / 'input.parquet'

            def put(parent, rows, at, limit=10):
                pq.write_table(pa.table(dict(zip(('time', 'asset', 'price'), zip(*rows)))), path, row_group_size=1)
                return publish(root, 'daily', parent, path, keys=['time', 'asset'], width=10,
                               acquired_at=at, limit=limit)

            def values(version):
                return [x for table in read(root, 'daily', version, 1, 11, ['price'])
                        for x in table['price'].to_pylist()]

            v = put(None, [(10, 'B', 2), (1, 'A', 1), (1, 'A', 1), (11, 'A', 8)], 1)
            w = put(v, [(1, 'A', 3), (2, 'B', 4)], 2)
            self.assertEqual(values(v), [1, 2])
            self.assertEqual(values(w), [3, 4, 2])
            self.assertEqual(put(v, [(1, 'A', 3), (2, 'B', 4)], 2), w)
            self.assertEqual(put(w, [(2, 'B', 4), (1, 'A', 3)], 3), w)
            before = (root / 'current.json').read_bytes()
            with self.assertRaisesRegex(ValueError, 'conflicting'):
                put(w, [(2, 'B', 5), (2, 'B', 6)], 4)
            with self.assertRaisesRegex(ValueError, 'width'):
                put(w, [(3, 'B', 5)], 4, limit=2)
            with self.assertRaisesRegex(ValueError, 'stale'):
                put(v, [(2, 'B', 5)], 4)
            self.assertEqual(before, (root / 'current.json').read_bytes())

    def test_original_and_unknowns(self):
        from hashlib import sha256
        import pyarrow as pa
        import pyarrow.parquet as pq
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "store"
            path = Path(tmp) / "raw.parquet"

            def put(parent, at, digest):
                return publish(root, "daily", parent, path, keys=["time", "asset"], width=1,
                               acquired_at=at, expected_sha256=digest)

            def original(values):
                table = pa.table({"time": [2, 1, 2], "asset": ["B", "A", "B"],
                                  "value": pa.array(values, type=pa.float64())})
                pq.write_table(table, path, row_group_size=1)
                return sha256(path.read_bytes()).hexdigest()

            first = original([None, 0., None])
            v = put(None, None, first)
            second = original([2., None, 2.])
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                put(v, 5, first)
            w = put(v, 5, second)
            for bad in (float("nan"), float("inf")):
                with self.assertRaisesRegex(ValueError, "non-finite"):
                    put(w, 6, original([2., bad, 2.]))
            with self.assertRaisesRegex(ValueError, "stale"):
                put(w, None, original([3., 0., 3.]))
            for version, expected in ((v, [0., None]), (w, [None, 2.])):
                self.assertEqual([t["value"][0].as_py() for t in read(root, "daily", version, 1, 3)], expected)
