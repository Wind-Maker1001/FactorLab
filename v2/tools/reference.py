"""Run in the baseline process with V1 installed; emit common numerical cases."""
import ast
from datetime import date
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from factorlab.backtest.fees import FeeRule, FeeSchedule


revision = '7118a57b677c3e2f4ef7f9341b11b36126c37250'
source = 'src/factorlab_research/external_validation/monte_carlo.py'
raw = subprocess.check_output(['git', '-C', sys.argv[1], 'show', f'{revision}:{source}'])
# Isolate the actual V1 update after drawing innovations. V1 uses decimal log returns.
update, = (n for n in ast.walk(ast.parse(raw)) if isinstance(n, ast.Assign) and n.lineno == 527)
step = compile(ast.Expression(update.value), source, 'eval')
paths = []
for residuals in ([2, -1, 0, 0.25] * 64, [100, 0]):
    h = 0.0001
    values = []
    for r in residuals:
        h = float(eval(step, {'np': np, 'omega': .02 / 10000, 'alpha': .07,
                              'beta': .90, 'shock': r / 100, 'h': h}))
        values.append(h * 10000)
    paths.append({'r': residuals, 'h': values})
fees = FeeSchedule([FeeRule(date.min, commission_bps=10, minimum_commission_cny=0, slippage_bps=0)])
commission = fees.calculate(date(2024, 1, 2), 'buy', 200).commission
Path(sys.argv[2]).write_text(json.dumps({'paths': paths, 'commission': commission}), encoding='utf8')
