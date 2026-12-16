"""BINANCE_VISION_USDM_METRICS daily ZIP, USDT-quoted instruments only."""
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO, TextIOWrapper
import re
from zipfile import ZipFile

STEP = 300_000
DAY = 86_400_000
FORMAT = 'BINANCE_VISION_USDM_METRICS'


def metrics_page(asset, day, content, *, acquired_at):
    from .updates import page
    d = date.fromisoformat(day)
    start = (d-date(1970,1,1)).days*DAY
    if (day != d.isoformat() or not re.fullmatch('[A-Z0-9_]+USDT',asset)
            or type(acquired_at) is not int or acquired_at < start+DAY):
        raise ValueError('expected USDT symbol and completed UTC day')
    expected = f'{asset}-metrics-{day}.csv'
    fields = ('create_time','symbol','sum_open_interest','sum_open_interest_value')
    samples = {}
    with ZipFile(BytesIO(content)) as archive:
        if archive.namelist() != [expected]:
            raise ValueError('unexpected metrics member')
        with archive.open(expected) as member, TextIOWrapper(member,encoding='utf-8-sig',newline='') as text:
            reader = csv.DictReader(text,strict=True)
            names = reader.fieldnames or []
            if len(names)!=len(set(names)) or not set(fields)<=set(names):
                raise ValueError('invalid metrics columns')
            for row in reader:
                if None in row or None in row.values() or row['symbol']!=asset:
                    raise ValueError('wrong metrics row or symbol')
                stamp = datetime.fromisoformat(row['create_time'])
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                if stamp.utcoffset().total_seconds() or stamp.date()!=d or stamp.minute%5 or stamp.second or stamp.microsecond:
                    raise ValueError('expected five-minute observation in UTC day')
                t = int(stamp.timestamp())*1000
                qty = row['sum_open_interest']
                nominal = row['sum_open_interest_value'] or None
                for value in (qty,nominal):
                    if value is not None and (not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?',value) or not Decimal(value).is_finite()):
                        raise ValueError('invalid OI value')
                record = dict(symbol=asset, observation_time=t, open_interest=qty,open_interest_notional=nominal)
                if samples.setdefault(t,record)!=record:
                    raise ValueError('conflicting metrics observation')
    batch = page(asset,'open_interest',start,start+DAY,[samples[t] for t in sorted(samples)],
                 complete=True,received_at=acquired_at,calendar=list(range(start,start+DAY,STEP)))
    return dict(batch,response=content)
