"""CLI for frozen buy-and-hold lifecycle study and original diagnostics."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from factorlab.research.multi_mechanism_bh import run, run_study

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('definition','data','output'):
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--diagnostic',action='store_true')
    parser.add_argument('--commit')
    args=parser.parse_args()
    if args.diagnostic:
        report=run(args.definition,args.data,args.output,diagnostic=True)
    else:
        if not args.commit:
            parser.error('--commit is required for formal study')
        report=run_study(args.definition,args.data,args.output,args.commit)
    print(json.dumps(report))
