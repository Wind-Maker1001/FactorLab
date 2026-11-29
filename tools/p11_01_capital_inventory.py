"""Read the existing Paper capital journal without opening an execution adapter."""
import json
from pathlib import Path
import sqlite3
from datetime import datetime, timezone

root = Path('/var/lib/factorlab-alpaca-paper/r01-return')
with sqlite3.connect((root / 'portfolio.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
    db.row_factory = sqlite3.Row
    def rows(query):
        return [dict(row) for row in db.execute(query)]
    result = dict(observed_at=datetime.now(timezone.utc).isoformat(),
        policy=rows('SELECT currency,budget,fee_rate,mode FROM capital_accounts'),
        allocations=rows('SELECT strategy,allocation,capital,initial_cash FROM portfolio_allocations'),
        claims=rows('SELECT strategy,symbol,quantity FROM portfolio_claims'),
        capital_events=[json.loads(row[0]) for row in db.execute('SELECT payload FROM capital_events')],
        unfinished_plans=rows("SELECT strategy,id,json_extract(payload,'$.phase') AS phase FROM portfolio_plans WHERE json_extract(payload,'$.phase') NOT IN ('COMPLETE','ABANDONED')"))
print(json.dumps(result, indent=2))
