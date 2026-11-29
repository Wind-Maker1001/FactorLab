"""Render static research figures beside their machine-readable source tables."""
import argparse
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
    curves['Buy and hold']=returns.BH.dropna()
    fig,axes=plt.subplots(2,1,figsize=(11,7),sharex=True,layout='constrained')
    for (label,r),color,style in zip(curves.items(),COLORS,['-','--',':']):
        nav=(1+r).cumprod()
        dd=nav/np.maximum.accumulate(np.r_[1.,nav])[1:]-1
        axes[0].plot(nav.index,nav,color=color,ls=style,lw=2,label=label)
        axes[1].plot(dd.index,dd*100,color=color,ls=style,lw=2,label=label)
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


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    render(args.source,args.output)
