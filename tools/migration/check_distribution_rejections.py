"""Executable archive attack checks; mutate synthetic local copies, never old evidence."""
import argparse
import io
import json
from pathlib import Path
import shutil
import stat
import tarfile
import warnings
import zipfile

from scan_distribution import scan


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('distributions',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    output=args.output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    if scan(args.distributions,output/'baseline-scan.json'):
        raise AssertionError('archive attack checks require a passing unmodified baseline')
    wheel=next(args.distributions.glob('*.whl'))
    source=next(args.distributions.glob('*.tar.gz'))
    cases={
        'credential':('factorlab/test_fixture.py',b"key = 'ghp_"+b'A'*36+b"'\n"),
        'legacy_import':('factorlab/test_fixture.py',b'import qbot.engine\n'),
        'parent_path':('../outside.py',b'# synthetic attack\n'),
        'windows_drive':('C:/outside.py',b'# synthetic attack\n'),
        'windows_relative_drive':('C:outside.py',b'# synthetic attack\n'),
        'windows_backslash':('factorlab\\..\\outside.py',b'# synthetic attack\n'),
        'unc_path':('\\\\server\\share\\outside.py',b'# synthetic attack\n'),
        'alternate_stream':('factorlab/data.txt:stream',b'synthetic attack'),
        'redundant_separator':('factorlab//demo.py',b'# synthetic attack\n'),
        'dot_alias':('factorlab/./demo.py',b'# synthetic attack\n'),
        'unsafe_directory':('../outside/',b''),
        'windows_device':('factorlab/CON.txt',b'synthetic attack'),
        'windows_trailing_dot':('factorlab/demo.py.',b'# synthetic attack\n'),
        'windows_trailing_space':('factorlab/demo.py ',b'# synthetic attack\n'),
        'local_dependency_url':('factorlab-0.1.0.dev0/requirements/private.lock.txt',
                                b'factorlab @ file:///D:/private/project\n'),
        'unbound_golden':('tests/research/fixtures/factor_golden/real.parquet',b'synthetic unbound sentinel'),
        'unbound_v69':('tests/fixtures/v69_original/fixture/v69_target_normal/unknown.parquet',b'synthetic unbound sentinel'),
        'changed_v69':('tests/fixtures/v69_original/fixture/v69_target_normal/daily.parquet',b'synthetic changed sentinel'),
        'unbound_v179_v182':('tests/fixtures/v179_v182_original/fixtures/target/unknown.parquet',b'synthetic unbound sentinel'),
        'changed_v179_v182':('tests/fixtures/v179_v182_original/fixtures/target/benchmark.parquet',b'synthetic changed sentinel'),
        'changed_p4_data':('tests/fixtures/p4_d01/repository/docs/data/p3-d03-summary.json',b'{}\n'),
        'unbound_p4_data':('tests/fixtures/p4_d01/repository/docs/data/unknown.json',b'{}\n'),
        'changed_p4_tool':('tests/fixtures/p4_d01/repository/tools/data/audit_p3_d03.py',b'# changed\n'),
        'unbound_p4_tool':('tests/fixtures/p4_d01/repository/tools/data/unknown.py',b'# unbound\n'),
        'raw_data':('data/private.csv',b'private,payload\n'),
        'duplicate_zip':('duplicate',b''),
        'zip_link':('factorlab/link.py',b'../../outside'),
        'tar_link':('link',b''),
    }
    results=[]
    for label,(name,body) in cases.items():
        directory=output/label
        directory.mkdir()
        shutil.copyfile(wheel,directory/wheel.name)
        shutil.copyfile(source,directory/source.name)
        if label in ('changed_p4_data','unbound_p4_data','changed_p4_tool','unbound_p4_tool'):
            target=directory/source.name
            old=directory/'original.archive'
            target.rename(old)
            with tarfile.open(old) as original, tarfile.open(target,'w:gz') as mutated:
                prefix=original.getmembers()[0].name.split('/',1)[0]+'/'
                for entry in original:
                    if entry.name!=prefix+name:
                        mutated.addfile(entry,original.extractfile(entry) if entry.isfile() else None)
                entry=tarfile.TarInfo(prefix+name)
                entry.size=len(body)
                mutated.addfile(entry,io.BytesIO(body))
        elif label=='tar_link':
            target=directory/source.name
            old=directory/'original.tar.gz'
            target.rename(old)
            with tarfile.open(old) as original, tarfile.open(target,'w:gz') as mutated:
                for entry in original:
                    mutated.addfile(entry,original.extractfile(entry) if entry.isfile() else None)
                entry=tarfile.TarInfo('factorlab-0.1.0.dev0/linked.py')
                entry.type=tarfile.SYMTYPE
                entry.linkname='../../outside'
                mutated.addfile(entry)
            old.rename(directory/'original.archive')
        else:
            with warnings.catch_warnings(), zipfile.ZipFile(directory/wheel.name,'a') as mutated:
                warnings.simplefilter('ignore',UserWarning)
                if label=='duplicate_zip':
                    member=mutated.namelist()[0]
                    mutated.writestr(member,mutated.read(member))
                elif label=='zip_link':
                    entry=zipfile.ZipInfo(name)
                    entry.create_system=3
                    entry.external_attr=(stat.S_IFLNK | 0o777)<<16
                    mutated.writestr(entry,body)
                else:
                    mutated.writestr(name,body)
        rejected=scan(directory,directory/'scan.json')
        if not rejected:
            raise AssertionError('archive attack accepted: '+label)
        results.append({'case':label,'status':'PASS_REJECTED'})
    (output/'receipt.json').write_text(json.dumps({'status':'PASS','cases':results,
        'scope':'synthetic archive mutations; not financial certification'},indent=2),encoding='utf-8')
    print('PASS:',len(results),'synthetic archive attacks rejected')


if __name__=='__main__':
    main()
