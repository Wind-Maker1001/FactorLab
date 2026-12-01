"""Polymarket public WS capture. Reconnect starts a new snapshot epoch."""
from dataclasses import replace
from decimal import Decimal
import json
import os
import subprocess
import time

from factorlab.data.evidence import archive_bytes, utc_now
from .client import at
from .polymarket import book
from .schema import OrderBookDelta, Source, timestamp

POLY_URL = 'wss://ws-subscriptions-clob.polymarket.com/ws/market'
KALSHI_URL = 'wss://api.elections.kalshi.com/trade-api/ws/v2'

# Native Windows TLS transport, matching the existing public REST transport choice.
WINDOWS_CAPTURE = r'''
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$ws=New-Object System.Net.WebSockets.ClientWebSocket
$stop=New-Object System.Threading.CancellationTokenSource
$stop.CancelAfter([int]$env:PM_SECONDS*1000)
try {
 $ws.ConnectAsync([Uri]$env:PM_WS_URL,$stop.Token).GetAwaiter().GetResult()
 [Console]::WriteLine('{"capture":"connected"}')
 if ($env:PM_SUBSCRIPTION) {
  $b=[Text.Encoding]::UTF8.GetBytes($env:PM_SUBSCRIPTION)
  $ws.SendAsync([ArraySegment[byte]]::new($b),[System.Net.WebSockets.WebSocketMessageType]::Text,$true,$stop.Token).GetAwaiter().GetResult()
 }
 $buffer=New-Object byte[] 65536
 $nextHeartbeat=[DateTime]::UtcNow.AddSeconds(10)
 while (!$stop.IsCancellationRequested -and $ws.State -eq 'Open') {
  $message=New-Object IO.MemoryStream
  do {
   $pending=$ws.ReceiveAsync([ArraySegment[byte]]::new($buffer),$stop.Token)
   while (!$pending.Wait(1000)) {
    if ([DateTime]::UtcNow -ge $nextHeartbeat -and $env:PM_HEARTBEAT -eq '1') {
     $ping=[Text.Encoding]::UTF8.GetBytes('PING')
     $ws.SendAsync([ArraySegment[byte]]::new($ping),[System.Net.WebSockets.WebSocketMessageType]::Text,$true,$stop.Token).GetAwaiter().GetResult()
     $nextHeartbeat=[DateTime]::UtcNow.AddSeconds(10)
    }
   }
   $r=$pending.GetAwaiter().GetResult()
   if ($r.MessageType -eq 'Close') { throw 'remote websocket close' }
   $message.Write($buffer,0,$r.Count)
  } while (!$r.EndOfMessage)
  $line=[Text.Encoding]::UTF8.GetString($message.ToArray())
  $message.Dispose()
  [Console]::WriteLine($line)
 }
} catch {
 if (!$stop.IsCancellationRequested) { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
} finally { $ws.Dispose(); $stop.Dispose() }
'''


def decode(message, source, tokens):
    events = message if isinstance(message, list) else [message]
    for event in events:
        kind = event.get('event_type')
        if kind == 'book':
            contract, outcome = tokens[event['asset_id']]
            yield book(event, source, contract, outcome, event['asset_id'], observation='websocket')
        elif kind == 'price_change':
            for change in event['price_changes']:
                contract, outcome = tokens[change['asset_id']]
                yield OrderBookDelta(source=at(source, platform_at=timestamp(event['timestamp'], unit='ms')),
                    contract_id=contract, token_id=change['asset_id'], outcome=outcome,
                    side='bid' if change['side'] == 'BUY' else 'ask', price=Decimal(change['price']),
                    quantity=Decimal(change['size']), operation='set', sequence=None, currency='USDC')


def capture(store, contracts, *, seconds=30, reconnects=1, platform='polymarket'):
    tokens = {v['token_id']: (c['contract_id'], v['label']) for c in contracts for v in c['outcomes'] if v['token_id']}
    subscription = json.dumps({'assets_ids': list(tokens), 'type': 'market'}) if platform == 'polymarket' else ''
    url = POLY_URL if platform == 'polymarket' else KALSHI_URL
    started = time.monotonic()
    for attempt in range(reconnects + 1):
        remaining = seconds - (time.monotonic() - started)
        if remaining < 1:
            break
        epoch = utc_now()
        synchronized = set()
        connected = False
        store.gap(platform, None, epoch, epoch, 'websocket_new_epoch_requires_snapshot')
        process = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', WINDOWS_CAPTURE],
            env={**os.environ, 'PM_WS_URL': url, 'PM_SECONDS': str(max(1, int(remaining))),
                 'PM_SUBSCRIPTION': subscription, 'PM_HEARTBEAT': '1' if platform == 'polymarket' else '0'},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for raw in process.stdout:
                received = utc_now()
                artifact = archive_bytes(raw, store.root / 'raw', platform, url, received)
                source = Source(platform=platform, endpoint=url, raw_sha256=artifact.sha256, received_at=received)
                if raw.strip() == b'PONG':
                    continue
                message = json.loads(raw.decode('utf-8-sig'))
                if isinstance(message, dict) and message.get('capture') == 'connected':
                    connected = True
                    store.page([], checkpoint='ws:' + platform, value={'connected_at': received})
                    continue
                for record in decode(message, source, tokens):
                    token = record.token_id
                    if type(record).__name__ == 'OrderBookSnapshot':
                        synchronized.add(token)
                    if token in synchronized:
                        store.page([record])
                    else:
                        store.gap(platform, record.contract_id, received, received, 'delta_before_snapshot')
            error = process.stderr.read().decode(errors='replace')
            code = process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if not connected:
            store.gap(platform, None, epoch, utc_now(), 'websocket_connection_not_established')
        elif not synchronized and platform == 'polymarket':
            store.gap(platform, None, epoch, utc_now(), 'websocket_no_snapshot_received')
        if code:
            store.gap(platform, None, epoch, utc_now(), 'websocket_transport_error: ' + error[:2000])
            # Authentication/policy failures are not reconnectable public access.
            if platform == 'kalshi' or any(status in error for status in ['401', '403', '451']):
                break
        else:
            break
