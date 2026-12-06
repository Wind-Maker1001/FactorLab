"""Record the installed research dependency versions and license metadata."""
import argparse
from importlib import metadata
import json
from pathlib import Path
import platform
from packaging.requirements import Requirement


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    pending = ['linearmodels', 'statsmodels', 'numpy', 'pandas', 'scipy', 'pyarrow', 'psutil', 'packaging', 'tzdata', 'PyYAML']
    records = {}
    while pending:
        name = pending.pop()
        key = name.lower().replace('_','-')
        if key in records:
            continue
        distribution = metadata.distribution(name)
        info = distribution.metadata
        requirements = []
        for text in distribution.requires or []:
            requirement = Requirement(text)
            if requirement.marker is None or requirement.marker.evaluate({'extra':''}):
                requirements.append(text)
                pending.append(requirement.name)
        licenses = [str(path) for path in distribution.files or [] if '/licenses/' in str(path).replace('\\','/')]
        records[key] = dict(name=info['Name'], version=distribution.version,
            requires_python=info.get('Requires-Python'),license=info.get('License'),
            license_expression=info.get('License-Expression'), license_files=licenses, requires_dist=requirements)
    result = dict(python=platform.python_version(), platform=platform.platform(), dependencies=records)
    Path(args.output).write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
