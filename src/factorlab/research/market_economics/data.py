"""Source-qualified, observed-only venue inputs for market-economics research."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from factorlab.data.exchange_history import Contract
from factorlab.data.hub.research import ResearchDataAdapter
from factorlab.research.data_versions import DataVersionStore


@dataclass(frozen=True)
class VenueData:
    contract: Contract
    bars: pd.DataFrame
    funding: pd.DataFrame
    qualification: dict
    current_rules: dict
    source_identity: dict
    version: str


def _archived_json(root, digest):
    path = root / 'sources' / digest
    if not path.exists():
        return None
    content = path.read_bytes()
    if sha256(content).hexdigest() != digest:
        raise ValueError('rule evidence digest mismatch')
    return json.loads(content)


def _current_rules(root, manifest, contract):
    evidence = []
    for binding in manifest['raw_bindings'].values():
        if binding['kind'] != 'receipt' or binding.get('status') != 200:
            continue
        endpoint = binding['endpoint']
        matches = (endpoint.endswith('/api/v4/futures/usdt/contracts/' + contract.symbol)
                   if contract.venue == 'gate' else
                   endpoint.endswith('/api/v2/mix/market/contracts')
                   and binding['params'].get('symbol') == contract.symbol
                   and binding['params'].get('productType') == contract.product_type)
        if not matches:
            continue
        receipt = _archived_json(root, binding['sha256'])
        payload = _archived_json(root, binding['raw_sha256'])
        if receipt is None or payload is None:
            continue
        if contract.venue == 'gate':
            row = payload
            if row['name'] != contract.symbol:
                raise ValueError('rule evidence contract identity differs')
            # Decimal-enabled contracts need a separately evidenced quantity step.
            lot = None if row['enable_decimal'] else Decimal(1)
            rules = dict(tick_size=Decimal(row['order_price_round']), lot_size=lot,
                         minimum_quantity=Decimal(str(row['order_size_min'])),
                         min_notional=None, quantity_unit='contracts',
                         contract_size=Decimal(row['quanto_multiplier']))
        else:
            if payload['code'] != '00000':
                raise ValueError('unsuccessful Bitget rule response')
            row, = [row for row in payload['data'] if row['symbol'] == contract.symbol]
            rules = dict(tick_size=Decimal(row['priceEndStep']) * Decimal(10) ** -int(row['pricePlace']),
                         lot_size=Decimal(row['sizeMultiplier']),
                         minimum_quantity=Decimal(row['minTradeNum']),
                         min_notional=Decimal(row['minTradeUSDT']), quantity_unit='base',
                         contract_size=Decimal(1))
        evidence.append(dict(**rules, observed_at=receipt['acquired_at'], endpoint=endpoint,
                             receipt_sha256=binding['sha256'], raw_sha256=binding['raw_sha256']))
    evidence.sort(key=lambda item: (item['observed_at'], item['receipt_sha256']))
    latest = evidence[-1] if evidence else {}
    return dict(status='CURRENT_SNAPSHOT_ONLY' if evidence else 'UNKNOWN',
                historical_verified=False, valid_from=None, valid_to=None,
                **latest, evidence=tuple(evidence))


def load_venue(root, version, symbol):
    """Load every pinned observation for a venue-qualified storage symbol.

    Rule receipts are optional portable evidence; when present their archived
    bytes are verified. Current snapshots never establish historical validity.
    """
    if version is None:
        raise ValueError('an explicit data version is required')
    root = Path(root)
    manifest = DataVersionStore(root).manifest(version)
    if manifest['version_id'] != version:
        raise ValueError('requested version differs from manifest identity')
    info = manifest['symbols'][symbol]
    contract = Contract(**info['contract'])
    if contract.venue not in {'gate', 'bitget'} or contract.instrument_id != symbol:
        raise ValueError('a Gate or Bitget venue-qualified symbol is required')
    identity = info.get('source_identity') or manifest['source_identity']
    if identity['provider'] != contract.venue.upper() + '_PUBLIC':
        raise ValueError('source provider differs from contract venue')
    adapter = ResearchDataAdapter(root, version)

    def observations(kind):
        parts = [part for key, part in manifest['partitions'].items()
                 if key.startswith(f'{symbol}/')]
        start = min(pd.Timestamp(part['first']) for part in parts).date().isoformat()
        end = max(pd.Timestamp(part['last']) for part in parts).date().isoformat()
        return adapter.read(kind, symbol=symbol, security_id=None, start=start, end=end,
                            knowledge_as_of=None).data

    bars = observations('hourly_bars')
    funding = observations('funding_rates')
    qualification = dict(info['qualification'])
    qualification.update(root=root.name, version=version, symbol=symbol,
                         historical_rules_verified=False,
                         historical_rules='UNVERIFIED',
                         mark_price='ABSENT' if funding['mark_price'].isna().all() else
                                    'OBSERVED_SETTLEMENT_MARKS_ONLY',
                         provenance_status=manifest.get('provenance_status', 'UNKNOWN'),
                         coverage=manifest['coverage'].get(symbol, {}),
                         observed_bars=len(bars), observed_funding=len(funding))
    return VenueData(contract, bars, funding, qualification,
                     _current_rules(root, manifest, contract), identity, version)
