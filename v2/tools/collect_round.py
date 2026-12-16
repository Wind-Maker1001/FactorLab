"""One serial, explicitly bounded USD-M collection round."""
import re

from usdm_collect import collect
from usdm_http import hourly_fetch, PageError


def collect_round(root, *, assets, start, end, cutoff, transport, clock, overlap=False):
    """assets maps each requested symbol to its UTC-ms listing time, in request order."""
    if not isinstance(assets, dict) or not assets or any(
            not re.fullmatch('[A-Z0-9._-]+', name) or type(t) is not int for name,t in assets.items()):
        raise ValueError('explicit symbols and listing times required')
    fetch = hourly_fetch(transport=transport, clock=clock)
    outcomes = []
    stopped = False
    calls = 0
    def counted(asset, a, b):
        nonlocal calls
        calls += 1
        return fetch(asset, a, b)
    for asset, onboard in assets.items():
        before = calls
        progress = {}
        try:
            result = collect(root, asset=asset, start=start, end=end, cutoff=cutoff,
                             onboard=onboard, fetch=counted, overlap=overlap, _progress=progress)
            result['status'] = 'pending' if result['pending'] else 'complete'
        except PageError as exc:
            stopped = exc.status in (418,429)
            result = dict(progress, asset=asset, status='rate_limited' if stopped else 'http_error', http_status=exc.status)
        except (ConnectionError, TimeoutError):
            result = dict(progress, asset=asset, status='interrupted')
        result['requests'] = calls-before
        outcomes.append(result)
        if stopped:
            break
    return dict(version=outcomes[-1]['version'], requests=calls, outcomes=outcomes, unattempted=list(assets)[len(outcomes):])
