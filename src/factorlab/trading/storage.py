"""SQLite paper metadata, one atomic account snapshot and event journal."""
from contextlib import contextmanager
from dataclasses import fields, is_dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
import json
import sqlite3
import time

from factorlab.errors import DataQualityError

from . import contracts
from .paper import Instrument, PaperState, Quote
from .state import OrderRecord

_TYPES = {c.__name__: c for c in (
    contracts.OrderIntent, contracts.OrderEvent, contracts.OrderExecution, contracts.FundingEvent, contracts.OrderSnapshot,
    contracts.Position, Instrument, PaperState, Quote, OrderRecord,
)}
_ENUMS = {c.__name__: c for c in (contracts.Market, contracts.Side, contracts.OrderType, contracts.OrderStatus)}
_PRIMITIVE_TYPES = frozenset((str, int, float, bool, type(None)))
_DATACLASS_FIELD_CACHE: dict[type, tuple[str, tuple[str, ...]] | None] = {}
for _cls in _TYPES.values():
    _DATACLASS_FIELD_CACHE[_cls] = (_cls.__name__, tuple(f.name for f in fields(_cls)))


def _dataclass_meta(cls):
    meta = _DATACLASS_FIELD_CACHE.get(cls, False)
    if meta is False:
        if is_dataclass(cls):
            meta = (cls.__name__, tuple(f.name for f in fields(cls)))
        else:
            meta = None
        _DATACLASS_FIELD_CACHE[cls] = meta
    return meta


def encode(value):
    t = type(value)
    if t in _PRIMITIVE_TYPES:
        return value
    if t is Decimal:
        return {"decimal": str(value)}
    if t is datetime:
        return {"utc": value.isoformat()}
    if t is dict:
        return {"map": [[k, encode(v)] for k, v in value.items()]}
    if t is list or t is tuple:
        return [encode(v) for v in value]
    if isinstance(value, Enum):
        return {"enum": t.__name__, "value": value.value}
    if isinstance(value, Decimal):
        return {"decimal": str(value)}
    if isinstance(value, datetime):
        return {"utc": value.isoformat()}
    meta = _dataclass_meta(t)
    if meta is not None:
        name, field_names = meta
        return {"type": name, "fields": {fname: encode(getattr(value, fname)) for fname in field_names
            if not ((t is contracts.OrderIntent and fname == "extended_hours" and not value.extended_hours)
                or (t is contracts.OrderEvent and fname == "execution_activities" and not value.execution_activities))}}
    if isinstance(value, dict):
        return {"map": [[k, encode(v)] for k, v in value.items()]}
    if isinstance(value, (tuple, list)):
        return [encode(v) for v in value]
    return value


def _decode_type(name, values):
    if name == "PaperState" and "short_proceeds" not in values:
        values["short_proceeds"] = {symbol: -p.quantity * p.entry_price
            for symbol, p in values["positions"].items() if p.quantity < 0}
    if name == "EquityMarginPolicy":
        from .portfolio_risk import EquityMarginPolicy
        return EquityMarginPolicy(**values)
    return _TYPES[name](**values)


def decode(value):
    t = type(value)
    if t is dict:
        n = len(value)
        if n == 1:
            if "decimal" in value:
                return Decimal(value["decimal"])
            if "utc" in value:
                return datetime.fromisoformat(value["utc"])
            if "map" in value:
                return {k: decode(v) for k, v in value["map"]}
        elif n == 2:
            if "type" in value and "fields" in value:
                return _decode_type(value["type"], {k: decode(v) for k, v in value["fields"].items()})
            if "enum" in value and "value" in value:
                return _ENUMS[value["enum"]](value["value"])
        if "map" in value:
            return {k: decode(v) for k, v in value["map"]}
        if "enum" in value:
            return _ENUMS[value["enum"]](value["value"])
        if "decimal" in value:
            return Decimal(value["decimal"])
        if "utc" in value:
            return datetime.fromisoformat(value["utc"])
        if "type" in value:
            return _decode_type(value["type"], {k: decode(v) for k, v in value["fields"].items()})
        return {k: decode(v) for k, v in value.items()}
    if t is list:
        return [decode(v) for v in value]
    return value


def _clone_funding_event(ev: contracts.FundingEvent) -> contracts.FundingEvent:
    """Clone FundingEvent with an isolated metadata dict (including when empty)."""
    meta = {
        k: (v if type(v) in _PRIMITIVE_TYPES else _clone_runtime(v))
        for k, v in ev.metadata.items()
    }
    clone = object.__new__(contracts.FundingEvent)
    object.__setattr__(clone, "account_id", ev.account_id)
    object.__setattr__(clone, "tran_id", ev.tran_id)
    object.__setattr__(clone, "symbol", ev.symbol)
    object.__setattr__(clone, "asset", ev.asset)
    object.__setattr__(clone, "income_type", ev.income_type)
    object.__setattr__(clone, "amount", ev.amount)
    object.__setattr__(clone, "event_time", ev.event_time)
    object.__setattr__(clone, "source", ev.source)
    object.__setattr__(clone, "event_id", ev.event_id)
    object.__setattr__(clone, "metadata", meta)
    return clone


def _metadata_signature(meta):
    """Typed signature for FundingEvent.metadata; returns None if values are non-primitive."""
    if type(meta) is not dict:
        return None
    sig = []
    for k, v in meta.items():
        tv = type(v)
        if tv not in _PRIMITIVE_TYPES:
            return None
        sig.append((k, tv, v))
    return sig


def _clone_runtime(value):
    """Fast copy for PaperState.runtime containers while sharing immutable values."""
    t = type(value)
    if t in _PRIMITIVE_TYPES or t is Decimal or t is datetime or isinstance(value, Enum):
        return value
    if t is dict:
        return {k: _clone_runtime(v) for k, v in value.items()}
    if t is list:
        return [_clone_runtime(v) for v in value]
    if t is tuple:
        return tuple(_clone_runtime(v) for v in value)
    if t is set:
        return {_clone_runtime(v) for v in value}
    if t in (contracts.OrderIntent, contracts.OrderEvent, contracts.OrderSnapshot,
             contracts.Position, Instrument, Quote, OrderRecord):
        return value
    if t is contracts.FundingEvent:
        return _clone_funding_event(value)
    from copy import deepcopy
    return deepcopy(value)


def _clone_paper_state(state: PaperState) -> PaperState:
    """Create an isolated PaperState copy without recursing into immutable records."""
    funding_events = {
        k: (_clone_funding_event(v) if type(v) is contracts.FundingEvent else _clone_runtime(v))
        for k, v in state.funding_events.items()
    }
    return PaperState(
        market=state.market,
        account_id=state.account_id,
        instruments=dict(state.instruments),
        cash=dict(state.cash),
        fee_rate=state.fee_rate,
        orders=dict(state.orders),
        positions=dict(state.positions),
        quotes=dict(state.quotes),
        confirmations=dict(state.confirmations),
        submissions=list(state.submissions),
        reconciled=state.reconciled,
        kill_switch=state.kill_switch,
        sequence=state.sequence,
        runtime=_clone_runtime(state.runtime),
        funding=dict(state.funding),
        funding_events=funding_events,
        equity_margin=state.equity_margin,
        short_proceeds=dict(state.short_proceeds),
    )


_ENCODER = json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False)


def dumps(value):
    return _ENCODER.encode(encode(value))


class PaperStore:
    """One controller per file; caps stop writes rather than deleting identity history.

    Defaults bound lifetime use to 1,000 orders, 10,000 events and a 32 MiB
    snapshot. Explicit continuous capacity persists in the journal and removes
    these lifetime limits on subsequent opens without deleting history;
    per-event size and identity checks remain unchanged.
    research_wal selects file-backed WAL with FULL commit synchronization for
    disposable research accounts; it does not relax transaction durability.
    """
    def __init__(self, path, *, max_orders=1000, max_events=10000, continuous_capacity=False,
                 research_wal=False, diagnostic_role="other", diagnostic_sink=None):
        if type(continuous_capacity) is not bool:
            raise ValueError("continuous_capacity must be a bool")
        if not 1 <= max_orders <= 1000 or not 1 <= max_events <= 10000:
            raise ValueError("storage limits exceed paper metadata budget")
        if diagnostic_role not in {"other", "controller", "protocol"}:
            raise ValueError("invalid diagnostic role")
        if diagnostic_sink is not None:
            import socket
            if (type(diagnostic_sink) is not socket.socket
                    or diagnostic_sink.family != socket.AF_UNIX
                    or diagnostic_sink.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_DGRAM):
                raise ValueError("diagnostic sink requires a local datagram socket")
        self.diagnostic_sink = diagnostic_sink
        self.diagnostic_role = diagnostic_role
        self.continuous_capacity = continuous_capacity
        self.max_orders = None if continuous_capacity else max_orders
        self.max_events = None if continuous_capacity else max_events
        self._initialize_transaction_state()
        self.db = sqlite3.connect(path, isolation_level=None)
        if research_wal:
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, payload TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        capacity_key = 'paper-store:continuous-capacity'
        if not continuous_capacity and self.event_payload(capacity_key) is not None:
            self.continuous_capacity = True
            self.max_orders = None
            self.max_events = None
        self._incremental = self.continuous_capacity
        if self._incremental:
            self._initialize_incremental_snapshot()

    def _initialize_transaction_state(self):
        self.commit_seconds = 0.
        self.commit_count = 0
        self.transaction_count = 0
        self.last_transaction = None
        self.last_transaction_times = None
        self._cached_payload = None
        self._cached_state = None
        self._encoded_orders_json = {}
        self._encoded_confirmations_json = {}
        self._encoded_funding_json = {}
        self._record_cache = {}
        self._records_loaded = False

    def _initialize_incremental_snapshot(self):
        with self.transaction():
            self.record_metadata('paper-store:continuous-capacity', True)
            kind = self.db.execute("SELECT type FROM sqlite_master WHERE name='snapshot'").fetchone()[0]
            if kind == 'view':
                return
            self._incremental = False
            previous = self.load()
            self._incremental = True
            self.db.execute("ALTER TABLE snapshot RENAME TO snapshot_legacy")
            self.db.execute("CREATE TABLE snapshot_core (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, payload TEXT NOT NULL, revision INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE snapshot_records (kind TEXT NOT NULL, identity TEXT NOT NULL, ordinal INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(kind,identity))")
            self.db.execute("CREATE INDEX snapshot_record_order ON snapshot_records(kind,ordinal)")
            self.db.execute("""CREATE VIEW snapshot AS SELECT id,version,
                json_set(payload,
                    '$.fields.orders.map', json((SELECT '[' || COALESCE(group_concat(payload,','),'') || ']' FROM (SELECT payload FROM snapshot_records WHERE kind='orders' ORDER BY ordinal))),
                    '$.fields.confirmations.map', json((SELECT '[' || COALESCE(group_concat(payload,','),'') || ']' FROM (SELECT payload FROM snapshot_records WHERE kind='confirmations' ORDER BY ordinal)))) AS payload
                FROM snapshot_core""")
            self.db.execute("""CREATE TRIGGER snapshot_update INSTEAD OF UPDATE ON snapshot BEGIN
                DELETE FROM snapshot_records;
                INSERT INTO snapshot_records SELECT 'orders', json_extract(value,'$[0]'), CAST(key AS INTEGER), value FROM json_each(NEW.payload,'$.fields.orders.map');
                INSERT INTO snapshot_records SELECT 'confirmations', json_extract(value,'$[0]'), CAST(key AS INTEGER), value FROM json_each(NEW.payload,'$.fields.confirmations.map');
                UPDATE snapshot_core SET version=NEW.version,
                    payload=json_set(NEW.payload,'$.fields.orders.map',json('[]'),'$.fields.confirmations.map',json('[]')),
                    revision=revision+1 WHERE id=OLD.id;
                END""")
            if previous is not None:
                self._save_incremental(previous)
            self.db.execute("DROP TABLE snapshot_legacy")
            self._cached_payload = self._cached_state = None

    def _save_incremental(self, state):
        row = self.db.execute("SELECT payload,revision FROM snapshot_core WHERE id=1").fetchone()
        if row != self._cached_payload:
            self._records_loaded = False
        if not self._records_loaded:
            self._record_cache.clear()
            for kind, key, ordinal, payload in self.db.execute(
                    "SELECT kind,identity,ordinal,payload FROM snapshot_records"):
                self._record_cache.setdefault(kind, {})[key] = (None, ordinal, payload)
            self._records_loaded = True
        enc = _ENCODER.encode
        changes = []
        for kind, values in (('orders', state.orders), ('confirmations', state.confirmations)):
            cache = self._record_cache.setdefault(kind, {})
            removed = cache.keys() - values.keys()
            self.db.executemany("DELETE FROM snapshot_records WHERE kind=? AND identity=?",
                ((kind, key) for key in removed))
            for key in removed:
                del cache[key]
            for ordinal, (key, value) in enumerate(values.items()):
                prior = cache.get(key)
                immutable = type(value) in (OrderRecord, contracts.OrderEvent)
                if prior is not None and prior[0] is value and prior[1] == ordinal and immutable:
                    continue
                payload = enc([key, encode(value)])
                if prior is None or prior[1:] != (ordinal, payload):
                    changes.append((kind, key, ordinal, payload))
                cache[key] = (value, ordinal, payload)
        self.db.executemany("INSERT INTO snapshot_records VALUES(?,?,?,?) ON CONFLICT(kind,identity) DO UPDATE SET ordinal=excluded.ordinal,payload=excluded.payload", changes)
        core = PaperState(**{f.name: getattr(state, f.name) for f in fields(PaperState)})
        core.orders, core.confirmations = {}, {}
        payload = self._dumps_paper_state(core)
        self.db.execute("INSERT INTO snapshot_core VALUES(1,?,?,1) ON CONFLICT(id) DO UPDATE SET version=excluded.version,payload=excluded.payload,revision=revision+1",
            (contracts.CONTRACT_VERSION, payload))
        revision = self.db.execute("SELECT revision FROM snapshot_core WHERE id=1").fetchone()[0]
        self._cached_payload = (payload, revision)
        self._cached_state = _clone_paper_state(state)

    def _sqlite_failure(self, primary, phase, started, cleanup=None):
        if not isinstance(primary, sqlite3.Error) and not isinstance(cleanup, sqlite3.Error):
            return
        if self.diagnostic_sink is None:
            return
        import socket

        def safe_chain(error):
            result, seen = [], set()
            while error is not None and id(error) not in seen and len(result) < 8:
                seen.add(id(error))
                code = getattr(error, 'sqlite_errorcode', None)
                name = getattr(error, 'sqlite_errorname', None)
                result.append(dict(type=next((t.__name__ for t in (
                    sqlite3.IntegrityError, sqlite3.OperationalError, sqlite3.ProgrammingError,
                    sqlite3.InternalError, sqlite3.NotSupportedError, sqlite3.DataError,
                    sqlite3.DatabaseError, sqlite3.InterfaceError, sqlite3.Error)
                    if isinstance(error, t)), 'non_sqlite_exception'),
                    code=code if type(code) is int and 0 <= code <= 2147483647 else None,
                    name=name if isinstance(name, str) and len(name) <= 64 and name.startswith('SQLITE_')
                    and name.isascii() and all(c.isupper() or c.isdigit() or c == '_' for c in name)
                    else None))
                error = error.__cause__ if error.__cause__ is not None else (
                    None if error.__suppress_context__ else error.__context__)
            return result

        try:
            payload = json.dumps(dict(event='sqlite_transaction_failure', role=self.diagnostic_role,
                phase=phase, elapsed_seconds=time.perf_counter() - started,
                primary=safe_chain(primary), cleanup_phase='ROLLBACK' if cleanup is not None else None,
                cleanup=safe_chain(cleanup)), separators=(',', ':')).encode('ascii')
            if len(payload) <= 4096:
                self.diagnostic_sink.send(payload, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
        except Exception:
            # Drop on full/closed sinks; never retry or replace the transaction exception.
            pass

    @contextmanager
    def transaction(self):
        started_at = datetime.now(timezone.utc)
        started = time.perf_counter()
        try:
            self.db.execute("BEGIN IMMEDIATE")
        except BaseException as primary:
            self._sqlite_failure(primary, 'BEGIN', started)
            raise
        phase = 'BODY'
        try:
            yield
            phase = 'COMMIT'
            commit_started = time.perf_counter()
            try:
                self.db.execute("COMMIT")
            finally:
                self.commit_seconds += time.perf_counter() - commit_started
                self.commit_count += 1
        except BaseException as primary:
            rollback_error = None
            try:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
            except BaseException as cleanup:
                rollback_error = cleanup
                primary.add_note('PaperStore rollback failed: ' + type(cleanup).__name__)
            self._cached_payload = None
            self._cached_state = None
            self._encoded_orders_json.clear()
            self._encoded_confirmations_json.clear()
            self._encoded_funding_json.clear()
            self._record_cache.clear()
            self._records_loaded = False
            self._sqlite_failure(primary, phase, started, rollback_error)
            raise
        finally:
            self.transaction_count += 1
            self.last_transaction = time.perf_counter() - started
            self.last_transaction_times = (started_at, datetime.now(timezone.utc))

    def _dumps_paper_state(self, state):
        if type(state) is not PaperState:
            return dumps(state)
        enc = _ENCODER.encode
        for cache, values in ((self._encoded_orders_json, state.orders),
                              (self._encoded_confirmations_json, state.confirmations),
                              (self._encoded_funding_json, state.funding_events)):
            for key in cache.keys() - values.keys():
                del cache[key]

        ord_cache = self._encoded_orders_json
        order_parts = []
        for k, v in state.orders.items():
            cached = ord_cache.get(k)
            if cached is not None and cached[0] is v and type(v) is OrderRecord:
                order_parts.append(cached[1])
            else:
                frag = "[" + enc(k) + "," + enc(encode(v)) + "]"
                if type(v) is OrderRecord:
                    ord_cache[k] = (v, frag)
                order_parts.append(frag)

        conf_cache = self._encoded_confirmations_json
        conf_parts = []
        for k, v in state.confirmations.items():
            cached = conf_cache.get(k)
            if cached is not None and cached[0] is v and type(v) is contracts.OrderEvent:
                conf_parts.append(cached[1])
            else:
                frag = "[" + enc(k) + "," + enc(encode(v)) + "]"
                if type(v) is contracts.OrderEvent:
                    conf_cache[k] = (v, frag)
                conf_parts.append(frag)

        fund_cache = self._encoded_funding_json
        fund_parts = []
        for k, v in state.funding_events.items():
            sig = _metadata_signature(v.metadata) if type(v) is contracts.FundingEvent else None
            cached = fund_cache.get(k)
            if (
                cached is not None
                and sig is not None
                and cached[2] == sig
                and cached[0] == v
            ):
                fund_parts.append(cached[1])
            else:
                frag = "[" + enc(k) + "," + enc(encode(v)) + "]"
                if sig is not None:
                    fund_cache[k] = (_clone_funding_event(v), frag, sig)
                else:
                    fund_cache.pop(k, None)
                fund_parts.append(frag)

        # Keys in strictly alphabetical order to match sort_keys=True byte-for-byte.
        return (
            '{"fields":{'
            '"account_id":' + enc(encode(state.account_id)) + ','
            '"cash":' + enc(encode(state.cash)) + ','
            '"confirmations":{"map":[' + ",".join(conf_parts) + ']},'
            '"equity_margin":' + enc(encode(state.equity_margin)) + ','
            '"fee_rate":' + enc(encode(state.fee_rate)) + ','
            '"funding":' + enc(encode(state.funding)) + ','
            '"funding_events":{"map":[' + ",".join(fund_parts) + ']},'
            '"instruments":' + enc(encode(state.instruments)) + ','
            '"kill_switch":' + enc(encode(state.kill_switch)) + ','
            '"market":' + enc(encode(state.market)) + ','
            '"orders":{"map":[' + ",".join(order_parts) + ']},'
            '"positions":' + enc(encode(state.positions)) + ','
            '"quotes":' + enc(encode(state.quotes)) + ','
            '"reconciled":' + enc(encode(state.reconciled)) + ','
            '"runtime":' + enc(encode(state.runtime)) + ','
            '"sequence":' + enc(encode(state.sequence)) + ','
            '"short_proceeds":' + enc(encode(state.short_proceeds)) + ','
            '"submissions":' + enc(encode(state.submissions)) +
            '},"type":"PaperState"}'
        )

    def load(self):
        if self._incremental and not self.db.in_transaction:
            self.db.execute("BEGIN")
            try:
                loaded = self.load()
                self.db.execute("COMMIT")
                return loaded
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        if self._incremental:
            row = self.db.execute("SELECT version,payload,revision FROM snapshot_core WHERE id=1").fetchone()
            if row is None:
                return None
            if row[0] != contracts.CONTRACT_VERSION:
                raise ValueError("unsupported persisted contract version")
            token = row[1:]
            if self._cached_state is not None and token == self._cached_payload:
                return _clone_paper_state(self._cached_state)
            loaded = decode(json.loads(row[1]))
            self._record_cache.clear()
            for kind, key, ordinal, payload in self.db.execute(
                    "SELECT kind,identity,ordinal,payload FROM snapshot_records ORDER BY kind,ordinal"):
                _, value = decode(json.loads(payload))
                getattr(loaded, kind)[key] = value
                self._record_cache.setdefault(kind, {})[key] = (value, ordinal, payload)
            self._records_loaded = True
            self._cached_payload = token
            self._cached_state = _clone_paper_state(loaded)
            return loaded
        row = self.db.execute("SELECT version,payload FROM snapshot WHERE id=1").fetchone()
        if row is None:
            return None
        if row[0] != contracts.CONTRACT_VERSION:
            raise ValueError("unsupported persisted contract version")
        payload = row[1]
        if self._cached_state is not None and payload == self._cached_payload:
            return _clone_paper_state(self._cached_state)
        loaded = decode(json.loads(payload))
        if type(loaded) is PaperState:
            self._cached_payload = payload
            self._cached_state = _clone_paper_state(loaded)
        return loaded

    def save(self, state):
        if not self.db.in_transaction:
            with self.transaction():
                return self.save(state)
        if not self._incremental and self.event_payload('paper-store:continuous-capacity') is not None:
            self.continuous_capacity = self._incremental = True
            self.max_orders = self.max_events = None
            self._cached_payload = self._cached_state = None
        if self.max_orders is not None and len(state.orders) > self.max_orders:
            raise ValueError("paper order storage budget exhausted")
        if self._incremental and type(state) is PaperState:
            self._save_incremental(state)
            return
        payload = self._dumps_paper_state(state)
        if not self.continuous_capacity and len(payload.encode("utf-8")) > 32 * 1024 * 1024:
            raise ValueError("paper snapshot storage budget exhausted")
        self.db.execute("INSERT INTO snapshot VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,payload=excluded.payload",
                        (contracts.CONTRACT_VERSION, payload))
        if type(state) is PaperState:
            self._cached_payload = payload
            self._cached_state = _clone_paper_state(state)
        else:
            self._cached_payload = None
            self._cached_state = None

    def record_event(self, event):
        if isinstance(event, contracts.FundingEvent):
            saved = self.event_payload(event.event_id)
            if saved is not None:
                previous = decode(json.loads(saved))
                if (not isinstance(previous, contracts.FundingEvent)
                        or contracts.funding_identity_key(previous) != contracts.funding_identity_key(event)):
                    raise DataQualityError("funding event identity conflict")
                return False
        return self.record_metadata(event.event_id, event)

    def event_payload(self, event_id):
        row = self.db.execute("SELECT payload FROM events WHERE id=?", (event_id,)).fetchone()
        return row[0] if row is not None else None

    def event_cursor(self):
        return self.db.execute("SELECT COALESCE(MAX(rowid), 0) FROM events").fetchone()[0]

    def order_events(self):
        """Yield authoritative reports in journal insertion order."""
        for cursor, payload in self.db.execute(
                "SELECT rowid, payload FROM events WHERE json_extract(payload, '$.type')='OrderEvent' ORDER BY rowid"):
            yield cursor, decode(json.loads(payload))

    def funding_events(self):
        """Yield authoritative confirmed funding settlements in journal insertion order."""
        for cursor, payload in self.db.execute(
                "SELECT rowid, payload FROM events WHERE json_extract(payload, '$.type')='FundingEvent' ORDER BY rowid"):
            yield cursor, decode(json.loads(payload))

    def record_metadata(self, event_id, value):
        """Append strategy evidence to the existing journal, without economic posting."""
        payload = dumps(value)
        saved = self.event_payload(event_id)
        if saved is not None:
            if saved != payload:
                raise ValueError("event identity reused with a different payload")
            return False
        if len(payload.encode("utf-8")) > 8192:
            raise ValueError("event metadata too large")
        if self.max_events is not None and self.db.execute("SELECT count(*) FROM events").fetchone()[0] >= self.max_events:
            raise ValueError("paper event storage budget exhausted")
        self.db.execute("INSERT INTO events VALUES(?,?)", (event_id, payload))
        return True

    def close(self):
        self.db.close()
