"""Render static research figures beside their machine-readable source tables."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
import pandas as pd

COLORS=['#257de0','#f47230','#00b894']


def render(source, output):
    source,output=Path(source),Path(output)
    output.mkdir(parents=True,exist_ok=True)
    plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,
                         'axes.labelcolor':'#191919','text.color':'#191919','figure.facecolor':'white'})
    curves={}
    for rank in (1,2):
        frame=pd.read_csv(source/f'walk-forward-rank-{rank}.csv',parse_dates=['date']).set_index('date')
        curves[f'Validation rank {rank}']=frame.strategy_return
    returns=pd.read_csv(source/'oos-returns.csv',index_col=0,parse_dates=True)
    # Failed collateral windows are not a continuous investable benchmark.
    if returns.BH.notna().all():
        curves['Buy and hold']=returns.BH
    fig,axes=plt.subplots(2,1,figsize=(11,7),sharex=True,layout='constrained')
    for series_index,((label,r),color,style) in enumerate(zip(curves.items(),COLORS,['-','--',':'])):
        nav=(1+r).cumprod()
        dd=nav/np.maximum.accumulate(np.r_[1.,nav])[1:]-1
        axes[0].plot(nav.index,nav,color=color,ls=style,lw=2,label=label)
        axes[1].plot(dd.index,dd*100,color=color,ls=style,lw=2,label=label)
        axes[0].annotate(label,xy=(nav.index[-1],nav.iloc[-1]),xytext=(8,series_index*16-16),
                         textcoords='offset points',fontsize=8,color='#191919')
    axes[0].margins(x=.2)
    axes[0].axhline(1,color='#666666',lw=1,ls='--',label='Cash')
    axes[0].set(title='Walk-forward net equity — historical conditional execution',ylabel='Equity / initial capital')
    axes[1].set(ylabel='Drawdown (%)',xlabel='UTC test date')
    for ax in axes:
        ax.grid(axis='y',alpha=.18)
        ax.legend(loc='best',frameon=False)
    fig.savefig(output/'equity-drawdown.png',dpi=160)
    plt.close(fig)
    table=pd.DataFrame(curves)
    table.to_csv(output/'equity-source-returns.csv')
    results=pd.read_csv(source/'candidate-results.csv')
    tested=results[results.stage.eq('test') & ~results.candidate_id.isin(['CASH','BH'])]
    agg=tested.groupby(['candidate_id','case']).net_return.mean().unstack()
    agg=agg.sort_index()
    if len(agg):
        fig,ax=plt.subplots(figsize=(11,max(4,len(agg)*.4)),layout='constrained')
        offsets=np.linspace(-.18,.18,len(agg.columns))
        for offset,case,color in zip(offsets,agg.columns,COLORS):
            ax.scatter(agg[case]*100,np.arange(len(agg))+offset,s=40,color=color,
                       edgecolors='white',linewidths=1.4,label=case)
        ax.set_yticks(np.arange(len(agg)),agg.index)
        ax.axvline(0,color='#666666',lw=1)
        ax.set(title='Cost sensitivity in actually selected test folds',xlabel='Mean 60-day net return (%)')
        ax.legend(frameon=False)
        ax.grid(axis='x',alpha=.18)
        fig.savefig(output/'cost-sensitivity.png',dpi=160)
        plt.close(fig)
        agg.to_csv(output/'cost-sensitivity-table.csv')
    matrix=table.corr(min_periods=30)
    fig,ax=plt.subplots(figsize=(6,5),layout='constrained')
    cmap=LinearSegmentedColormap.from_list('signed',['#257de0','#efefef','#ec4647'])
    image=ax.imshow(matrix,vmin=-1,vmax=1,cmap=cmap)
    ax.set_xticks(range(len(matrix)),matrix.columns,rotation=25,ha='right')
    ax.set_yticks(range(len(matrix)),matrix.columns)
    for i in range(len(matrix)):
        for j in range(len(matrix)):
            value=matrix.iloc[i,j]
            ax.text(j,i,'n/a' if pd.isna(value) else f'{value:.2f}',ha='center',va='center',color='#191919')
    ax.set_title('Common-calendar net-return correlation')
    fig.colorbar(image,ax=ax,label='Pearson correlation')
    fig.savefig(output/'correlation.png',dpi=160)
    plt.close(fig)
    matrix.to_csv(output/'correlation-table.csv')
    selections=json.loads((source/'folds.json').read_text())
    selected={f['fold']['id']:f['finalists'][0] for f in selections if f['finalists']}
    attribution=pd.read_csv(source/'attribution.csv')
    active=attribution[attribution['case'].eq('base') &
        attribution.apply(lambda r:selected.get(r['fold'])==r.candidate_id,axis=1)]
    contribution=active.groupby('symbol').net_pnl_usdt.sum()
    fig,ax=plt.subplots(figsize=(8,4),layout='constrained')
    bars=ax.barh(contribution.index,contribution.values,color=COLORS[0],height=.45,
                 edgecolor='white',linewidth=2,hatch='//')
    ax.axvline(0,color='#666666',lw=1)
    ax.bar_label(bars,fmt='%.2f',padding=5,color='#191919')
    ax.margins(x=.2)
    ax.set(title='Validation-rank-1 net P&L attribution',xlabel='Net P&L (USDT, selected test windows)')
    fig.savefig(output/'asset-contribution.png',dpi=160);plt.close(fig)
    contribution.to_csv(output/'asset-contribution-table.csv')
    risk=pd.read_csv(source/'risk'/'scenarios.csv')
    if not risk.empty and 'daily_cvar95' in risk:
        usable=risk.dropna(subset=['daily_cvar95'])
        models=list(usable.model.unique())
        fig,axes=plt.subplots(1,len(models),figsize=(max(8,len(models)*3.5),max(4,usable.candidate.nunique()*.4)),
                              layout='constrained',squeeze=False,sharey=True)
        names=sorted(usable.candidate.unique())
        for ax,model in zip(axes[0],models):
            subset=usable[usable.model.eq(model)].set_index('candidate').reindex(names)
            ax.errorbar(subset.daily_cvar95*100,np.arange(len(names)),
                        xerr=subset.ci95_half_width*100,fmt='o',color=COLORS[0],markersize=7,capsize=3)
            ax.set_yticks(np.arange(len(names)),names)
            ax.set(title=model,xlabel='Daily CVaR95 (%)')
            ax.grid(axis='x',alpha=.18)
        fig.suptitle('Training-calibrated conditional risk — 95% Monte Carlo error intervals')
        fig.savefig(output/'conditional-risk.png',dpi=160);plt.close(fig)


def render_supplement(source, output, kind):
    source, output = Path(source), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({'font.size': 9, 'axes.spines.top': False,
        'axes.spines.right': False, 'text.color': '#191919', 'figure.facecolor': 'white'})
    if kind == 'overlay':
        returns = pd.read_csv(source/'returns.csv', parse_dates=['date'])
        returns = returns.loc[returns['case'].eq('base')]
        for base, rows in returns.groupby('base_id'):
            table = rows.pivot(index='date', columns='arm', values='strategy_return').sort_index()
            table.to_csv(output/f'{base}-plot-source.csv')
            fig, axes = plt.subplots(4, 2, figsize=(13, 12), layout='constrained', sharex=True)
            for pair, dynamic in zip(axes, 'BCDE'):
                for i, arm in enumerate(['A', dynamic, f'static_{dynamic}']):
                    nav = (1+table[arm]).cumprod()
                    dd = nav / np.maximum.accumulate(np.r_[1., nav])[1:] - 1
                    for ax, values in zip(pair, [nav, dd*100]):
                        ax.plot(table.index, values, color=COLORS[i], ls=['-', '--', ':'][i], lw=2, label=arm)
                    pair[0].annotate(arm, (table.index[-1], nav.iloc[-1]),
                        xytext=(1.01, .8-.14*i), textcoords='axes fraction', color='#191919',
                        arrowprops=dict(arrowstyle='-', color='#666666', lw=.7))
                pair[0].set(ylabel=f'{dynamic}: equity index')
                pair[1].set(ylabel='Drawdown (%)')
                for ax in pair:
                    ax.grid(axis='y', alpha=.18)
                    ax.legend(frameon=False, ncol=3)
                    ax.margins(x=.12)
            fig.suptitle(f'{base}: same-base overlay versus static scaling — historical reuse')
            fig.savefig(output/f'{base}-paired.png', dpi=150)
            plt.close(fig)
    else:
        daily = pd.read_csv(source/'daily-returns.csv', parse_dates=['date'])
        daily.to_csv(output/'lifecycle-plot-source.csv', index=False)
        for case, rows in daily.groupby('case'):
            folds = sorted(rows.fold.unique())
            fig, axes = plt.subplots(5, 2, figsize=(13, 13), layout='constrained')
            for ax, fold in zip(axes.flat, folds):
                subset = rows.loc[rows.fold.eq(fold)]
                for i, name in enumerate(['BH-A', 'BH-B']):
                    book = subset.loc[subset.benchmark.eq(name)].sort_values('date')
                    ax.plot(book.date, book.equity/10000, color=COLORS[i],
                        ls=['-', '--'][i], lw=2, label=name)
                    valuation = book.loc[book.valuation_only]
                    if len(valuation):
                        ax.axvline(valuation.date.iloc[0], color='#666666', ls=':', lw=1)
                    ax.annotate(name, (book.date.iloc[-1], book.equity.iloc[-1]/10000),
                        xytext=(1.01, .65-.15*i), textcoords='axes fraction', color='#191919',
                        arrowprops=dict(arrowstyle='-', color='#666666', lw=.7))
                ax.set(title=fold, ylabel='Equity / 10,000 USDT')
                ax.grid(axis='y', alpha=.18)
                ax.legend(frameon=False)
                ax.margins(x=.15)
                ax.tick_params(axis='x', rotation=25)
            fig.suptitle(f'{case}: BH lifecycle equity; dotted date = valuation-only termination')
            fig.savefig(output/f'{case}-lifecycle.png', dpi=150)
            plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--supplement', choices=['overlay', 'bh'])
    args=parser.parse_args()
    if args.supplement:
        render_supplement(args.source, args.output, args.supplement)
    else:
        render(args.source,args.output)
