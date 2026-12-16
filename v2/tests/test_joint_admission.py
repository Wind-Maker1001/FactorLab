from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_external_execution import session


class JointAdmission(TestCase):
    def test_account_cut(self):
        for asset in ('stock','perp'):
            for mode in ('clean','cash','manual','canceled','missing','split','stale','after_cash','after_cancel','at_entry'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp),asset,mode)

    def exercise(self, root, asset, mode):
        h,t,w = session(root,asset)
        with h:
            p = h.portfolio
            w.acceptance_history = self.fail
            source = w.opening_snapshot('initial')
            source['history'] = dict(w.scope,oid='X-60',symbol='X',through=0,complete=True,
                                     account_lifetime=True,outcome='history',ever_accepted=False)
            log = []
            def mutate(kind):
                if kind=='cash':source['cash']='10'
                if kind=='manual':
                    source['open_orders']['manual']=dict(symbol='X',remote='other' if asset=='stock' else 45,
                        qty=2,filled=0,tif='GTC',limit=str(t['X']['price']),reduce_only=False)
                if kind=='canceled':source['history']['ever_accepted']=True

            def joint(request):
                log.append('joint')
                mutate(mode)
                image = deepcopy(source)
                for part in (image,image['history']):
                    part.update(challenge=request['challenge'],account_cut='venue-cut-1')
                if mode=='missing':del image['history']
                if mode=='split':image['history']['account_cut']='venue-cut-2'
                if mode=='stale':image['history']['challenge']='old'
                # Later changes are not visible in an already captured image.
                if mode=='after_cash':mutate('cash')
                if mode=='after_cancel':mutate('canceled')
                return image

            def send(request):
                log.append('send')
                if mode=='at_entry':mutate('canceled')
                return w.ack
            w.admission_snapshot = joint
            w.send = send
            w.account_snapshot = Mock(wraps=w.opening_snapshot)
            sent = mode in ('clean','after_cash','after_cancel','at_entry')
            self.assertEqual(h.tick(60,t),sent)
            self.assertEqual(log,['joint','send'] if sent else ['joint'])
            self.assertEqual(p._adapter.cut(p.venue),(0,0))
            self.assertEqual(p.account.pending['X-60']['status'],'LIVE' if sent else 'READY')
            if not sent:self.assertGreater(p.account.reserved,0)
            if mode in ('after_cancel','at_entry'):self.assertTrue(source['history']['ever_accepted'])
            if mode=='after_cash':self.assertEqual(source['cash'],'10')
