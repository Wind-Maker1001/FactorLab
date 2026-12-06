"""Record installed numerical distributions and PyPI wheel compatibility metadata."""
import argparse
import importlib.metadata as metadata
import json
from pathlib import Path
import sys
from urllib.request import urlopen


def audit():
    installed={}
    for name in ('QuantLib','scipy','numpy','psutil'):
        dist=metadata.distribution(name)
        installed[name]=dict(version=dist.version,requires_python=dist.metadata.get('Requires-Python'),
            license_expression=dist.metadata.get('License-Expression'),license_summary=(dist.metadata.get('License') or '')[:500],
            wheel=dist.read_text('WHEEL'),installed_bytes=sum(dist.locate_file(f).stat().st_size
                for f in dist.files if dist.locate_file(f).is_file()))
    published={}
    for name in ('QuantLib','scipy','open-source-risk-engine'):
        url=f'https://pypi.org/pypi/{name}/json'
        with urlopen(url,timeout=60) as response:
            data=json.load(response)
        relevant=[dict(filename=f['filename'],size=f['size'],requires_python=f.get('requires_python'))
                  for f in data['urls'] if f['filename'].endswith('.whl') and
                  ('win_amd64' in f['filename']) and any(tag in f['filename'] for tag in ('cp313','cp314','abi3'))]
        published[name]=dict(url=url,version=data['info']['version'],requires_python=data['info'].get('requires_python'),
            license_summary=(data['info'].get('license') or '')[:500],license_expression=data['info'].get('license_expression'),
            windows_relevant_wheels=relevant)
    return dict(python=sys.version,installed=installed,published=published)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    args.output.write_text(json.dumps(audit(),indent=2)+'\n',encoding='utf-8')
    print(args.output)


if __name__=='__main__':
    main()
