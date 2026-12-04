"""Static one-axis slices from saved research surfaces; never executes candidates."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from factorlab.research.parameter_surface import load_surface


PALETTES = {
    'light': dict(surface='#ffffff', ink='#191919', secondary='#666666', grid='#e7e7e7', accent='#257de0'),
    'dark': dict(surface='#191919', ink='#efefef', secondary='#9c9c9c', grid='#303030', accent='#338ced'),
}


def render_slices(surface, output, *, metric='net_return', mode='light'):
    """Facet on other coordinates; missing/failed metrics appear as labeled gaps.

    Points are not joined: a rendered slice does not invent adjacency across a
    sparse/conditional parameter space. Companion CSV provides every cell value.
    """
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter
    rows = load_surface(Path(surface).read_text(encoding='utf-8'))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    palette = PALETTES[mode]
    groups = {}
    for row in rows:
        for axis in row.candidate.coordinates:
            others = tuple(sorted((k, v) for k, v in row.candidate.coordinates.items() if k != axis))
            groups.setdefault((row.candidate.strategy_id, row.candidate.purpose, axis, others), []).append(row)
    paths, cells = [], []
    for number, ((strategy, purpose, axis, others), group) in enumerate(sorted(groups.items(), key=lambda p: str(p[0]))):
        windows = sorted({(r.context.start, r.context.window_id, r.context.role) for r in group})
        fig, panels = plt.subplots(1, len(windows), figsize=(5*len(windows), 5.5), squeeze=False, sharey=True,
                                   facecolor=palette['surface'], layout='constrained')
        fig.suptitle(f'{strategy.title()}: {metric} by {axis} · {purpose}', color=palette['ink'], fontsize=16)
        for panel, (_, window, role) in zip(panels[0], windows):
            sample = sorted([r for r in group if r.context.window_id == window and r.context.role == role],
                            key=lambda r: str(r.candidate.coordinates[axis]))
            sample.sort(key=lambda r: (r.candidate.coordinates[axis] is None,
                r.candidate.coordinates[axis] if isinstance(r.candidate.coordinates[axis], (int,float)) else 0))
            panel.set_facecolor(palette['surface'])
            labels, values, notes = [], [], []
            coordinates = [r.candidate.coordinates[axis] for r in sample]
            numeric = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in coordinates)
            positions = coordinates if numeric else list(range(len(sample)))
            for i, row in enumerate(sample):
                value = row.value(metric)
                labels.append(str(row.candidate.coordinates[axis]))
                values.append(value.value)
                if value.status == 'OK':
                    panel.scatter(positions[i], value.value, s=70, color=palette['accent'],
                                  edgecolor=palette['surface'], linewidth=1.5, zorder=3)
                else:
                    panel.text(positions[i], .05, '× unavailable', transform=panel.get_xaxis_transform(),
                               ha='center', fontsize=9, color=palette['ink'], rotation=45)
                cells.append(dict(strategy=strategy, purpose=purpose, window=window, role=role, axis=axis,
                    slice=json.dumps(dict(others)), candidate_id=row.candidate.candidate_id,
                    coordinate=row.candidate.coordinates[axis], metric=metric,
                    value=value.value, status=value.status, reason=value.reason))
            valid = [(i,v) for i,v in enumerate(values) if v is not None]
            if valid:
                i, value = max(valid, key=lambda p:p[1])
                panel.annotate(f'peak {value:.2%}' if metric=='net_return' else f'peak {value:.4g}',
                    (positions[i],value), xytext=(0,14), textcoords='offset points', ha='center',
                    color=palette['ink'], fontsize=10)
            root = Path(surface).parent / strategy
            stability_path = root / (window+'/stability.json' if role != 'TEST' else 'test-stability.json')
            if stability_path.exists():
                diagnostic = json.loads(stability_path.read_text())
                stable = {key for region in diagnostic['regions'] for key in region}
                for i, row in enumerate(sample):
                    if row.candidate.candidate_id in stable and values[i] is not None:
                        panel.scatter(positions[i], values[i], s=180, facecolors='none', edgecolors=palette['ink'], linewidths=1)
                notes.append('Ring: stable-region member' if stable else 'No stable region')
            lock_path = Path(surface).parent/'selection-lock.json'
            if lock_path.exists() and (role=='TEST' or window=='f2'):
                lock = json.loads(lock_path.read_text())
                notes.extend(f'{name}: {selection["selected_id"] or "absent"}'
                             for name,selection in lock['selections'][strategy].items())
            panel.set_title(f'{window} · {role}', color=palette['ink'], fontsize=12, pad=14)
            panel.set_xticks(positions, labels)
            padding = (max(positions)-min(positions) or 1) * .2
            panel.set_xlim(min(positions)-padding, max(positions)+padding)
            panel.margins(y=.35)
            panel.set_xlabel(axis, color=palette['secondary'])
            panel.set_ylabel(metric, color=palette['secondary'])
            if metric=='net_return':
                panel.yaxis.set_major_formatter(PercentFormatter(1))
            panel.tick_params(colors=palette['secondary'])
            panel.grid(axis='y', color=palette['grid'], linewidth=.6)
            for spine in panel.spines.values():
                spine.set_visible(False)
            panel.text(0, -.25, '\n'.join(notes), transform=panel.transAxes,
                       va='top', fontsize=9, color=palette['secondary'])
        fig.supxlabel('Historical-reuse pseudo-OOS · Test markers are descriptive, never a new selection',
                      color=palette['secondary'], fontsize=10)
        target = output/f'{strategy}-{axis}-{number}-{mode}.png'
        fig.savefig(target, dpi=150, facecolor=palette['surface'])
        plt.close(fig)
        paths.append(target)
    with (output/'slice-values.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(cells[0]))
        writer.writeheader()
        writer.writerows(cells)
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--surface', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--metric', default='net_return')
    parser.add_argument('--mode', choices=tuple(PALETTES), default='light')
    args = parser.parse_args(argv)
    for path in render_slices(args.surface, args.output, metric=args.metric, mode=args.mode):
        print(path)


if __name__ == '__main__':
    main()
