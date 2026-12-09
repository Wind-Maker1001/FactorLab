"""Durable maintenance occurrences and dependency reconciliation over registered handlers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Protocol

from factorlab.strategies.controller_lock import controller_lock


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def identity(value):
    return sha256(encode(value).encode()).hexdigest()


def instant(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if result.tzinfo is None:
        raise ValueError('Maintenance timestamps require a timezone')
    return result.astimezone(timezone.utc)


class NotReady(Exception):
    """An external prerequisite has not arrived; this does not spend a retry."""


class Retryable(Exception):
    """An explicitly recoverable execution failure."""


@dataclass(frozen=True)
class Work:
    """Immutable computation identity excludes consumer-specific occurrence identity."""
    inputs: dict
    parameters: dict
    payload: dict


class Handler(Protocol):
    def prepare(self, context: dict) -> Work: ...
    def execute(self, work: Work, directory: Path, operation: str) -> dict: ...
    def recover(self, work: Work, directory: Path, operation: str) -> dict | None: ...


class Registry:
    def __init__(self):
        self.handlers = {}
        self.calendars = {}

    def register(self, name, version, handler):
        key = (name, version)
        if key in self.handlers:
            raise ValueError('Handler version already registered')
        self.handlers[key] = handler

    def calendar(self, name, function):
        if name in self.calendars:
            raise ValueError('Calendar already registered')
        self.calendars[name] = function


def validate_contract(contract, registry):
    if contract['schema_version'] != 1 or not contract['id'] or not contract['version']:
        raise ValueError('Unsupported maintenance contract')
    trigger = contract['trigger']
    if trigger['kind'] not in {'interval', 'calendar', 'event'}:
        raise ValueError('Unregistered trigger kind')
    if trigger['kind'] == 'calendar' and trigger['calendar'] not in registry.calendars:
        raise ValueError('Unregistered calendar')
    if trigger['kind'] == 'interval' and trigger['seconds'] <= 0:
        raise ValueError('Interval must be positive')
    instant(trigger['start'])
    nodes = contract['nodes']
    names = [node['id'] for node in nodes]
    if not nodes or len(set(names)) != len(names):
        raise ValueError('Unique maintenance nodes required')
    visited = set()
    for node in nodes:
        if (node['handler'], node['version']) not in registry.handlers:
            raise ValueError('Unregistered maintenance handler/version')
        optional = node.get('optional_depends_on', [])
        if (len(set(optional)) != len(optional) or set(optional) & set(node['depends_on'])):
            raise ValueError('Optional dependencies must be unique and distinct from required dependencies')
        if not (set(node['depends_on']) | set(optional)) <= visited:
            raise ValueError('Nodes must be topologically ordered')
        resources = node['resources']
        if resources['cpu'] <= 0 or resources['memory_mb'] <= 0:
            raise ValueError('Positive resource requirements required')
        retry = node['retry']
        if retry['attempts'] < 1 or retry['backoff_seconds'] < 0:
            raise ValueError('Invalid retry policy')
        visited.add(node['id'])
    return contract


class MaintenanceStore:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS occurrences(
                id TEXT PRIMARY KEY, contract TEXT NOT NULL, period TEXT NOT NULL,
                context TEXT NOT NULL, UNIQUE(contract,period));
              CREATE TABLE IF NOT EXISTS nodes(
                occurrence TEXT NOT NULL, name TEXT NOT NULL, job TEXT,
                state TEXT NOT NULL, reason TEXT, receipt TEXT,
                PRIMARY KEY(occurrence,name));
              CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, handler TEXT NOT NULL, version TEXT NOT NULL,
                work TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL DEFAULT 0, reason TEXT, receipt TEXT);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            with db:
                yield db
        finally:
            db.close()

    def snapshot(self):
        with self.connect() as db:
            return {name: [dict(row) for row in db.execute('SELECT * FROM ' + name)]
                    for name in ('occurrences', 'nodes', 'jobs')}


class Coordinator:
    """One bounded tick; registered handlers own data and artifact semantics."""
    def __init__(self, store, registry, root, *, cpu, memory_mb, workers=2):
        self.store, self.registry = store, registry
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.cpu, self.memory_mb, self.workers = cpu, memory_mb, workers

    def materialize(self, contract, now, events):
        trigger = contract['trigger']
        start = instant(trigger['start'])
        key = identity(dict(id=contract['id'], version=contract['version'], trigger=trigger))
        if trigger['kind'] == 'calendar':
            periods = self.registry.calendars[trigger['calendar']](trigger, start, now)
        elif trigger['kind'] == 'event':
            periods = [event for event in events if event['type'] == trigger['event']]
        else:
            count = int((now-start).total_seconds() // trigger['seconds']) + 1
            limit = trigger['catchup_limit']
            with self.store.connect() as db:
                existing = {r[0] for r in db.execute('SELECT period FROM occurrences WHERE contract=?', (key,))}
            from datetime import timedelta
            periods = []
            for index in range(max(0, count)):
                at = start + timedelta(seconds=index*trigger['seconds'])
                period = at.isoformat()
                if period not in existing:
                    periods.append(dict(period=period, due_at=period, knowledge_cutoff=period))
                if len(periods) >= limit:
                    break
        with self.store.connect() as db:
            for period in periods:
                due = instant(period['due_at'])
                if due < start or due > now:
                    continue
                cutoff = instant(period['knowledge_cutoff'])
                if cutoff > now:
                    continue
                occurrence = identity(dict(contract=key, period=period['period']))
                context = dict(period, contract=contract['id'], contract_version=contract['version'],
                               configuration=contract.get('configuration', {}))
                db.execute('INSERT OR IGNORE INTO occurrences VALUES(?,?,?,?)',
                           (occurrence, key, period['period'], encode(context)))
                for node in contract['nodes']:
                    db.execute('INSERT OR IGNORE INTO nodes VALUES(?,?,NULL,\'WAITING\',NULL,NULL)',
                               (occurrence, node['id']))
        return key

    def tick(self, contract, *, now=None, events=()):
        contract = validate_contract(contract, self.registry)
        now = instant(now or datetime.now(timezone.utc))
        with controller_lock(self.store.path, 'maintenance-coordinator') as acquired:
            if not acquired:
                return self.store.snapshot()
            key = self.materialize(contract, now, events)
            while True:
                selected, allocated_cpu, allocated_memory = [], 0, 0
                with self.store.connect() as db:
                    occurrences = db.execute('SELECT * FROM occurrences WHERE contract=? ORDER BY period', (key,)).fetchall()
                    for occurrence in occurrences:
                        context = dict(json.loads(occurrence['context']), configuration=contract.get('configuration', {}))
                        for node in contract['nodes']:
                            state = db.execute('SELECT * FROM nodes WHERE occurrence=? AND name=?',
                                               (occurrence['id'], node['id'])).fetchone()
                            if state['state'] in {'SUCCEEDED', 'BLOCKED', 'EXPIRED'}:
                                continue
                            dependencies = {r['name']: r for r in db.execute(
                                'SELECT * FROM nodes WHERE occurrence=?', (occurrence['id'],))}
                            if any(dependencies[name]['state'] in {'BLOCKED', 'EXPIRED'} for name in node['depends_on']):
                                self._node(db, occurrence['id'], node['id'], 'BLOCKED', 'DEPENDENCY_FAILED')
                                continue
                            if not all(dependencies[name]['state'] == 'SUCCEEDED' for name in node['depends_on']):
                                continue
                            deadline = context.get('deadline')
                            if deadline and now >= instant(deadline) and state['job'] is None:
                                self._node(db, occurrence['id'], node['id'], 'EXPIRED', 'EFFECTIVE_BOUNDARY_PASSED')
                                continue
                            handler = self.registry.handlers[node['handler'], node['version']]
                            node_context = dict(context, now=now.isoformat(), node=node,
                                dependencies={name: json.loads(dependencies[name]['receipt'])
                                    for name in node['depends_on'] + node.get('optional_depends_on', [])
                                    if dependencies[name]['state'] == 'SUCCEEDED'})
                            if state['job'] is not None:
                                record = db.execute('SELECT * FROM jobs WHERE id=?', (state['job'],)).fetchone()
                                work = Work(**json.loads(record['work']))
                                job = state['job']
                            else:
                                try:
                                    work = handler.prepare(node_context)
                                except (NotReady, Retryable) as error:
                                    self._node(db, occurrence['id'], node['id'], 'WAITING', str(error))
                                    continue
                                except ValueError as error:
                                    self._node(db, occurrence['id'], node['id'], 'BLOCKED', str(error))
                                    continue
                                job = identity(dict(handler=node['handler'], version=node['version'],
                                                    inputs=work.inputs, parameters=work.parameters))
                            db.execute('INSERT OR IGNORE INTO jobs(id,handler,version,work,state) VALUES(?,?,?,?,\'READY\')',
                                       (job, node['handler'], node['version'], encode(work.__dict__)))
                            db.execute('UPDATE nodes SET job=? WHERE occurrence=? AND name=?',
                                       (job, occurrence['id'], node['id']))
                            record = db.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
                            if record['state'] in {'SUCCEEDED', 'BLOCKED'}:
                                db.execute('UPDATE nodes SET state=?,reason=?,receipt=? WHERE occurrence=? AND name=?',
                                    (record['state'], record['reason'], record['receipt'], occurrence['id'], node['id']))
                                continue
                            if record['next_at'] > now.timestamp() or any(item[0] == job for item in selected):
                                continue
                            resource = node['resources']
                            if resource['cpu'] > self.cpu or resource['memory_mb'] > self.memory_mb:
                                self._node(db, occurrence['id'], node['id'], 'BLOCKED', 'RESOURCE_BUDGET_EXCEEDED')
                                continue
                            if (len(selected) >= self.workers or allocated_cpu+resource['cpu'] > self.cpu
                                    or allocated_memory+resource['memory_mb'] > self.memory_mb):
                                continue
                            allocated_cpu += resource['cpu']
                            allocated_memory += resource['memory_mb']
                            selected.append((job, handler, Work(**json.loads(record['work'])), dict(node, deadline=deadline)))
                if not selected:
                    # Successful shared jobs can unblock consumers without another execution.
                    with self.store.connect() as db:
                        changed = db.execute('''UPDATE nodes SET state='SUCCEEDED',reason=NULL,
                          receipt=(SELECT receipt FROM jobs WHERE jobs.id=nodes.job)
                          WHERE state='WAITING' AND job IN (SELECT id FROM jobs WHERE state='SUCCEEDED')''').rowcount
                    if changed:
                        continue
                    break
                with ThreadPoolExecutor(max_workers=len(selected)) as pool:
                    list(pool.map(lambda item: self._execute(item, now), selected))
            return self.store.snapshot()

    @staticmethod
    def _node(db, occurrence, name, state, reason):
        db.execute('UPDATE nodes SET state=?,reason=? WHERE occurrence=? AND name=?',
                   (state, reason, occurrence, name))

    def _execute(self, item, now):
        job, handler, work, node = item
        directory = self.root/job
        directory.mkdir(exist_ok=True)
        started_attempt = False
        try:
            receipt = handler.recover(work, directory, job)
            if receipt is None:
                if node.get('deadline') and now >= instant(node['deadline']):
                    raise ValueError('EFFECTIVE_BOUNDARY_PASSED')
                with self.store.connect() as db:
                    record = db.execute('SELECT attempts FROM jobs WHERE id=?', (job,)).fetchone()
                    if record['attempts'] >= node['retry']['attempts']:
                        db.execute('UPDATE jobs SET state=\'BLOCKED\',reason=\'RETRIES_EXHAUSTED\' WHERE id=?', (job,))
                        return
                    attempt = record['attempts'] + 1
                    db.execute('UPDATE jobs SET state=\'RUNNING\',attempts=? WHERE id=?', (attempt, job))
                started_attempt = True
                receipt = handler.execute(work, directory, job)
            with self.store.connect() as db:
                db.execute('UPDATE jobs SET state=\'SUCCEEDED\',receipt=?,reason=NULL WHERE id=?', (encode(receipt), job))
        except NotReady as error:
            with self.store.connect() as db:
                db.execute('UPDATE jobs SET state=\'WAITING\',attempts=attempts-?,next_at=?,reason=? WHERE id=?',
                           (int(started_attempt), now.timestamp()+max(1, node.get('readiness_seconds', 60)), str(error), job))
        except Retryable as error:
            with self.store.connect() as db:
                attempts = db.execute('SELECT attempts FROM jobs WHERE id=?', (job,)).fetchone()[0] + int(not started_attempt)
                state = 'BLOCKED' if attempts >= node['retry']['attempts'] else 'READY'
                db.execute('UPDATE jobs SET state=?,attempts=?,next_at=?,reason=? WHERE id=?',
                    (state, attempts, now.timestamp()+max(1, node['retry']['backoff_seconds']*2**max(0, attempts-1)), str(error), job))
        except ValueError as error:
            with self.store.connect() as db:
                db.execute('UPDATE jobs SET state=\'BLOCKED\',reason=? WHERE id=?', (str(error), job))
