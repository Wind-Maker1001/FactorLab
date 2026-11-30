"""Static, single-series research figures with an accompanying inspectable CSV."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path


def render(study, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    output.mkdir(parents=True, exist_ok=True)
    with (output / 'hourly-indicative-edge.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['time_utc', 'conditional_indicative_edge_usdc', 'executable'])
        for row in study['rows']:
            writer.writerow([row['time'], row['indicative_edge'], False])
    with (output / 'capacity-curves.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=['capital_usd', 'capacity', 'net_profit', 'utilization', 'status', 'reason'])
        writer.writeheader()
        writer.writerows(study['capital_curves'])
    plt.rcParams.update({'font.size': 10, 'axes.spines.top': False, 'axes.spines.right': False,
                         'axes.edgecolor': '#999999', 'text.color': '#191919',
                         'axes.labelcolor': '#191919', 'xtick.color': '#666666', 'ytick.color': '#666666',
                         'figure.facecolor': 'white', 'axes.facecolor': 'white'})
    fig, ax = plt.subplots(figsize=(11, 4.5), layout='constrained')
    times, values = [], []
    previous = None
    for row in study['rows']:
        at = datetime.fromisoformat(row['time'])
        if previous and (at - previous).total_seconds() > 3600:
            times.append(at)
            values.append(float('nan'))
        times.append(at)
        values.append(float(row['indicative_edge']) if row['indicative_edge'] is not None else float('nan'))
        previous = at
    ax.plot(times, values, color='#257de0', linewidth=2)
    ax.axhline(0, color='#999999', linewidth=.7)
    ax.set(title='Fed 2026 outcome basket: hourly conditional price deviation (level A)',
           ylabel='USDC per one-unit basket: 1 - sum(history prices)', xlabel='UTC date')
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %d'))
    ax.grid(axis='y', color='#dddddd', linewidth=.5)
    fig.savefig(output / 'indicative-edge.png', dpi=160)
    plt.close(fig)
    # Unknown capacity cannot be drawn as a flat zero curve. Show explicit
    # missing-data panels and ship the requested five-scale table alongside it.
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6), layout='constrained')
    for ax, (field, title, unit) in zip(axes, [
            ('capacity', 'Capacity', 'Contracts'), ('net_profit', 'Net profit', 'USD'),
            ('utilization', 'Capital utilization', 'Fraction')]):
        observed = [r for r in study['capital_curves'] if r[field] is not None]
        ax.set_xscale('log')
        ax.set_xlim(80, 1250000)
        ax.set_xticks([100, 1000, 10000, 100000, 1000000], ['100', '1k', '10k', '100k', '1m'])
        ax.set(title=title, xlabel='Initial capital (USD)', ylabel=unit)
        if observed:
            ax.plot([r['capital_usd'] for r in observed], [r[field] for r in observed],
                    color='#257de0', linewidth=2, marker='o', markersize=8)
        else:
            ax.set_yticks([])
            ax.text(.5, .5, 'NOT IDENTIFIABLE\nNo full-basket depth + PIT fees',
                    ha='center', va='center', transform=ax.transAxes)
    fig.savefig(output / 'capacity-curves.png', dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    render(json.loads(args.study.read_text(encoding='utf-8')), args.output)


if __name__ == '__main__':
    main()
