from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import Host
from fl2.publication import windows


def lots(asset, now, forecast, state, config):
    owner = config['instance']
    state.setdefault('slots', []).append(now)
    if owner == 'A':
        state['variance'] = forecast['variance']
        return {owner: dict(symbol='X', quantity=2, expires_at=now+60)}, state
    if forecast is not None:
        raise AssertionError('unexpected rule input')
    return {}, state


def validate(asset, row):
    if row.get('variance', 0) < 1:
        raise ValueError('variance below policy minimum')


lots.validate_forecast = validate


class Forecast(TestCase):
    def test_inputs(self):
        for asset in ('stock', 'perp'):
            for checkpoint in (False, True):
                with self.subTest(asset=asset, checkpoint=checkpoint), TemporaryDirectory() as root:
                    self.exercise(root, asset, checkpoint)

    def exercise(self, root, asset, checkpoint):
        installed = {k:(1,lots) for k in 'AB'}
        ticks = {'X':dict(price=100 if asset=='stock' else 100000,volume=4,tradable=True)}
        spec = dict(model='m',model_version=1,unit='u')
        row = dict(asset=asset,model='m',version=1,unit='u',observed_at=30,published_at=60,
                   effective_at=60,expires_at=120,variance=4)
        _, window = next(windows([dict(row,model='n',variance=9),row],[{'time':60}]))
        with Host(root,asset,installed,inputs={'A':spec}) as h:
            self.assertTrue(h.tick(60,ticks,forecast=window))
            self.assertEqual(h.portfolio.account.state['A']['state']['variance'],4)
            self.assertTrue(h.portfolio.account.pending)
            if checkpoint:
                h.portfolio.checkpoint()
        for wrong in (None, {'A':dict(spec,model_version=2)}):
            with self.assertRaises(ValueError):
                Host(root,asset,installed,inputs=wrong)
        with Host(root,asset,installed,inputs={'A':spec}) as h:
            a = h.portfolio.account
            self.assertFalse(h.tick(60,ticks,forecast=window))
            active = dict(row,expires_at=900)
            for t,f,reason in [(120,window,'expired'),(180,dict(active,version=2),'version'),
                               (240,None,'missing'),(300,dict(active,variance=.5),'policy minimum'),
                               (360,dict(active,published_at=400),'expired')]:
                self.assertTrue(h.tick(t,ticks,forecast=f))
                self.assertIn(reason,h.unavailable['A'])
                self.assertIn(str(t),h.unavailable['A'])
                self.assertEqual(a.positions['X'],{'A':2})
                self.assertFalse(a.pending)
            self.assertEqual(a.state['A']['state']['slots'],[60])
            self.assertEqual(a.state['B']['state']['slots'],[60,120,180,240,300,360])
            h.tick(420,ticks,due={'B'})
            self.assertFalse(h.unavailable)
            h.pause('A',480)
            h.tick(480,ticks)
            self.assertFalse(h.unavailable)
            h.resume('A',540)
            h.switch('A',7,lots,540,state={},inputs=dict(spec,model_version=2))
            if checkpoint:
                h.portfolio.checkpoint()
        installed['A'] = (7,lots)
        with self.assertRaises(ValueError):
            Host(root,asset,installed,inputs={'A':spec})
        with Host(root,asset,installed,inputs={'A':dict(spec,model_version=2)}) as h:
            h.tick(540,ticks,forecast=active)
            self.assertIn('version',h.unavailable['A'])
            h.tick(600,ticks,forecast=dict(active,version=2,variance=8))
            self.assertFalse(h.unavailable)
            h.tick(900,ticks,forecast=dict(active,version=2))
            self.assertIn('expired',h.unavailable['A'])
            self.assertEqual(h.portfolio.account.state['A']['state'],dict(slots=[600],variance=8))

    def test_legacy_binding(self):
        with TemporaryDirectory() as root:
            args = root,'stock',{'B':(1,lots)}
            with Host(*args) as h:
                self.assertEqual(h.portfolio.account.state['B'],dict(version=1,state={}))
                h.portfolio.checkpoint()
            with Host(*args) as h:
                self.assertTrue(h.tick(60,{},forecast={'unused':1}))
                self.assertEqual(h.portfolio.account.state['B']['state']['slots'],[60])
