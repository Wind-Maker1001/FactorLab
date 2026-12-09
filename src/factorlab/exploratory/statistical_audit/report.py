"""Derivative-only report of caller-declared audit inputs and computed tables."""
from ..report import _table
from .delivery import MARKERS, write_json


def write_report(destination, tables, evidence, panel, regimes):
    write_json(destination / 'input_audit.json', evidence)
    sections = ['# Exploratory statistical audit', ' · '.join(MARKERS),
        'Caller-declared input contract is bound in input_audit.json. Source hashes establish byte identity, not PIT qualification or vendor correctness.',
        'HAC and joint-date block-bootstrap intervals are conditional diagnostics. Holm corrections do not remove sample-selection bias. Missing observations remain missing; quintile contrasts are not executed portfolio returns.',
        f'Signal sessions: {len(panel)}; factors: {len(panel.columns)}; observed regimes: {regimes.nunique()}.']
    for filename, frame in tables.items():
        frame.to_csv(destination / filename, index=False)
        sections.extend(['## ' + filename, _table(frame)])
    (destination / 'report.md').write_text('\n\n'.join(sections) + '\n', encoding='utf-8')
