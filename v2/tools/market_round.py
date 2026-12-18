"""One ordered USD-M collection pass; restart from the published store."""
import json
from hashlib import sha256
from pathlib import Path
from fl2 import updates
from datetime import date, timedelta

from collect_round import collect_round
from usdm_funding import collect_funding
from usdm_http import PageError
from vision_backfill import backfill
from fl2.vision_metrics import DAY


_FIELDS = {'bars_1h': {'onboard','overlap'}, 'funding': {'overlap_ms'}, 'open_interest': {'overlap'}}


def _scope(result, task, cutoff):
    stream = task['stream']
    start, end = task['start'], task['end']
    if stream == 'bars_1h':
        window = result['window']
    else:
        boundary = cutoff if stream == 'funding' else (date(1970,1,1)+timedelta(days=cutoff//DAY)).isoformat()
        if stream == 'open_interest':
            start, end = date.fromisoformat(start).isoformat(), date.fromisoformat(end).isoformat()
        stop = min(end, boundary)
        window = [start,stop] if start < stop else None
        result['window'] = window
    if window is None:
        result['status'] = 'no_eligible_window'
    elif result['status'] == 'complete' and window != [start,end]:
        result['status'] = 'complete_window'


def retained_rounds(root):
    """Read complete scheduler outcomes independently of published fact editions."""
    for path in (Path(root)/'rounds').glob('*.json'):
        yield json.loads(updates._verified_bytes(path,path.stem))


def run_round(root, *, tasks, cutoff, transport, clock, root_id=None):
    """Each task specifies stream, asset, start, end and the stream's explicit overlap policy.

    Supplying the stable SupplyCatalog root_id retains the complete result under rounds/.
    Bars also require onboard. Vision dates are ISO; other times are UTC ms.
    Each version is the task's last published page or its starting edition, not a later store head.
    Task status describes collection scope only, not research usability or trading eligibility.
    Transport returns (status, body) or (status, body, headers) with a header mapping.
    Only 418/429 outcomes expose retry_after when supplied, verbatim and unscheduled.
    Re-submit the same tasks for recovery, not a cursor inferred from the last HTTP call.
    """
    if root_id is not None and (not isinstance(root_id,str) or not root_id.strip()):
        raise ValueError('expected nonempty root ID')
    if type(cutoff) is not int or not isinstance(tasks,list) or not tasks:
        raise ValueError('ordered tasks and UTC-ms cutoff required')
    for task in tasks:
        stream = task['stream']
        if stream not in _FIELDS or set(task) != {'stream','asset','start','end'} | _FIELDS[stream]:
            raise ValueError('explicit task range and stream-specific options required')
    outcomes = []
    requests = 0
    def send(method,url):
        nonlocal requests, retry_after
        requests += 1
        response = transport(method,url)
        if len(response) == 2:
            return response
        status, body, headers = response
        if status in (418,429):
            retry_after = next((v for k,v in headers.items() if k.lower() == 'retry-after'), None)
        return status, body
    common = dict(root=root,cutoff=cutoff,transport=send,clock=clock)
    for index,task in enumerate(tasks):
        retry_after = None
        before = requests
        progress = {}
        args = task.copy()
        stream = args.pop('stream')
        try:
            if stream == 'bars_1h':
                assets = {args.pop('asset'):args.pop('onboard')}
                result = collect_round(**common,assets=assets,**args)['outcomes'][0]
            elif stream == 'funding':
                result = collect_funding(**common,_progress=progress,**args)
                result['status'] = 'reconciled_range' if args['overlap_ms'] is None else 'incremental_pass'
            else:
                result = backfill(**common,_progress=progress,**args)
                result['status'] = 'pending' if any(d['status']!='complete' for d in result['days']) else 'complete'
            if result['status'] not in ('rate_limited','http_error','interrupted'):
                _scope(result,task,cutoff)
        except PageError as exc:
            result = dict(progress,status='rate_limited' if exc.status in (418,429) else 'http_error',http_status=exc.status)
        except (ConnectionError,TimeoutError):
            result = dict(progress,status='interrupted')
        result.update(index=index,task=task.copy(),requests=requests-before)
        if retry_after is not None:
            result['retry_after'] = retry_after
        if root_id is not None:
            result['root_id'] = root_id
        outcomes.append(result)
        if result['status']=='rate_limited':
            break
    result = dict(cutoff=cutoff,version=outcomes[-1]['version'],requests=requests,outcomes=outcomes,
                unattempted=tasks[len(outcomes):])
    if root_id is not None:
        directory = Path(root)/'rounds'
        directory.mkdir(parents=True,exist_ok=True)
        content = updates._encode(result)
        updates._put(directory/(sha256(content).hexdigest()+'.json'),content)
    return result
