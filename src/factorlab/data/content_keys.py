from __future__ import annotations
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import shutil
import zlib
from factorlab.data.native_scan import MISSING

def table_name(source,table,archive=''):
    if source=='BigQuant':
        return table
    if source=='CNRDS':
        if archive.startswith('CNSP_'):
            return '个股日回报率'
        if archive.startswith('IORD_'):
            return '基金重仓流通股'
        return Path(archive).stem
    return re.sub(r'\d+$','',table)


def exact_table(root,label,receipts):
    ident=hashlib.sha256(label.encode()).hexdigest()[:24]
    output=root/'aggregates'
    output.mkdir(exist_ok=True)
    path=output/(ident+'.sqlite')
    source_bytes=sum(Path(r.get('database',r.get('sqlite_path'))).stat().st_size for r in receipts if r['status']=='FULL_CONTENT_SCANNED')
    if shutil.disk_usage(output).free < source_bytes*3 + 12*1024**3:
        raise OSError('Insufficient exact-sort workspace with 12 GiB reserve for '+label)
    if path.exists():
        path.unlink()
    dest=sqlite3.connect(path)
    dest.execute('pragma journal_mode=OFF')
    dest.execute('pragma synchronous=OFF')
    dest.execute('pragma cache_size=-65536')
    dest.execute('create table records(part text,key text,payload text,subject text)')
    dest.execute('create table enums(part text,field text,value text,n integer)')
    total=covered=nulls=0
    temporal_relations=defaultdict(int)
    variants=set()
    for r in receipts:
        if r['status']!='FULL_CONTENT_SCANNED':
            continue
        native='sheets' in r
        source=sqlite3.connect(r['database'] if native else r['sqlite_path'])
        if native:
            configs={s['sheet']:s for s in r['sheets'] if not s.get('empty')}
            def rows():
                nonlocal total,covered,nulls
                for sheet,key,payload,subject in source.execute('select sheet,key,payload,subject from records'):
                    total+=1
                    config=configs[sheet]
                    fields=config['keys']
                    variants.add(tuple(fields))
                    values=json.loads(key) if key is not None else []
                    missing=bool(fields) and any(v is None or v in MISSING for v in values)
                    nulls+=missing
                    actual=json.dumps([fields,values],ensure_ascii=False,separators=(',',':')) if fields and not missing else None
                    covered+=actual is not None
                    # Compare by field names, not physical column order.
                    record=dict(zip(config['headers'],json.loads(zlib.decompress(payload) if isinstance(payload,bytes) else payload)))
                    canonical=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
                    yield r['id'],actual,zlib.compress(canonical,1),subject
        else:
            fields=r['key_coverage']['fields']
            variants.add(tuple(fields))
            nulls+=r['key_coverage']['null_key_rows']
            def rows():
                nonlocal total,covered
                for key,payload,part in source.execute('select key,payload,partition from rows'):
                    total+=1
                    actual=json.dumps([fields,json.loads(key)],ensure_ascii=False,separators=(',',':')) if key is not None else None
                    covered+=actual is not None
                    record=json.loads(zlib.decompress(payload) if isinstance(payload,bytes) else payload)
                    for earlier,later in (('start_date','end_date'),('report_date','publish_date'),('register_date','ex_date'),('exright_date','allot_listdate')):
                        a,b=record.get(earlier),record.get(later)
                        if isinstance(a,dict) and isinstance(b,dict) and ('$datetime' in a or '$date' in a) and ('$datetime' in b or '$date' in b):
                            temporal_relations[earlier+'>'+later] += next(iter(a.values()))[:10] > next(iter(b.values()))[:10]
                    subject=record.get('instrument',record.get('instrument_id'))
                    yield r['id'],actual,payload,json.dumps(subject) if subject is not None else None
        batch=[]
        for row in rows():
            batch.append(row)
            if len(batch)>=5000:
                dest.executemany('insert into records values(?,?,?,?)',batch)
                batch.clear()
        if batch:
            dest.executemany('insert into records values(?,?,?,?)',batch)
        has_enums = 'enum_stats' in r or any('enum_distinct' in f for s in r.get('sheets',[]) for f in s.get('fields',[]))
        if has_enums:
            query = 'select field,value,sum(n) from enums group by field,value' if native else 'select field,value,count from enums'
            dest.executemany('insert into enums values(?,?,?,?)',((r['id'],field,value,count) for field,value,count in source.execute(query)))
        dest.commit()
        source.close()
    dest.execute('create index key_index on records(key)')
    dest.execute('create index enum_index on enums(part,field,value)')
    duplicate=excess=conflict=overlap=0
    for count,distinct,parts in dest.execute('select count(*),count(distinct payload),count(distinct part) from records where key is not null group by key having count(*)>1'):
        duplicate+=1
        excess+=count-1
        conflict+=distinct>1
        overlap+=parts>1
    subjects=dest.execute('select count(distinct subject) from records').fetchone()[0]
    enum_changes=[]
    ordered = sorted((r.get('member',r.get('job',{}).get('member','')),r['id']) for r in receipts if r['status']=='FULL_CONTENT_SCANNED')
    prior={}
    enum_fields={part:[f for (f,) in dest.execute('select distinct field from enums where part=?',(part,))] for _,part in ordered}
    for member,part in ordered:
        for field in enum_fields[part]:
            if field in prior:
                previous=prior[field]
                added=dest.execute('select count(*) from (select value from enums where part=? and field=? except select value from enums where part=? and field=?)',(part,field,previous,field)).fetchone()[0]
                removed=dest.execute('select count(*) from (select value from enums where part=? and field=? except select value from enums where part=? and field=?)',(previous,field,part,field)).fetchone()[0]
                if added or removed:
                    enum_changes.append(dict(partition=part,previous_partition=previous,field=field,kind='EXACT_CATEGORICAL_SET_CHANGE',added_values=added,removed_values=removed,order='LEXICAL_MEMBER_ORDER',interpretation='OBSERVED_DOMAIN_CHANGE_NOT_AUTOMATIC_ERROR'))
            prior[field]=part
    dest.close()
    path.unlink()  # Per-table sort workspace; source checkpoints remain intact.
    return dict(temporal_relation_anomalies=dict(temporal_relations),enum_changes=enum_changes,checked_rows=total,key_covered_rows=covered,missing_key_rows=nulls,duplicate_keys=duplicate,
                duplicate_excess_rows=excess,conflicting_keys=conflict,overlapping_partition_keys=overlap,
                subjects=subjects,candidate_key_variants=[list(v) for v in sorted(variants)])
