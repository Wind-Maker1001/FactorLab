"""One-shot official facts for sizing the independent Paper execution instance."""
from datetime import datetime, timezone
import json
from urllib.request import Request, urlopen
from factorlab.integrations.alpaca.http import AlpacaConfig, PaperHTTP

config = AlpacaConfig.from_file('/etc/factorlab-alpaca-paper/paper-secret.json')
http = PaperHTTP(config)
assets = [http.request('GET', '/v2/assets/' + symbol) for symbol in ('F', 'SNAP')]
request = Request('https://data.alpaca.markets/v2/stocks/quotes/latest?symbols=F,SNAP&feed=iex',
    headers={'APCA-API-KEY-ID': config.key_id, 'APCA-API-SECRET-KEY': config.secret_key})
with urlopen(request, timeout=15) as response:
    quotes = json.load(response)
print(json.dumps(dict(observed_at=datetime.now(timezone.utc).isoformat(),
    clock=http.request('GET', '/v2/clock'),
    assets=[{key: asset.get(key) for key in ('symbol', 'status', 'tradable', 'marginable',
        'shortable', 'easy_to_borrow', 'maintenance_margin_requirement')} for asset in assets],
    quotes=quotes, methods={'GET': 4}), indent=2))
