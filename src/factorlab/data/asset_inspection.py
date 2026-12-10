from __future__ import annotations
import hashlib
import json
import re
import zipfile
from collections import defaultdict
from pathlib import PurePosixPath
from pypdf import PdfReader

DATA_EXT = {'.xlsx', '.xls', '.csv', '.parquet', '.dbf', '.dta'}


META_LIMIT = 8 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def format_of(header):
    if header.startswith((b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')):
        return 'ZIP'
    if header.startswith(b'7z\xbc\xaf\x27\x1c'):
        return '7Z'
    if header.startswith(b'%PDF-'):
        return 'PDF'
    return 'UNKNOWN'


def category(name):
    rules = [('adjustment_factors', r'adjust.?factor|调整因子'),
             ('capital_structure', r'Capchg|Cptl|股本'),
             ('identity_names', r'basic_info|name_change|Co$|公司基本|公司曾用|招股|首发上市|instruments'),
             ('industry', r'industry|行业'), ('indices_constituents', r'IDX|index|指数|成分'),
             ('trading_status', r'status|suspend|_st$|limit_price|停牌|特殊处理'),
             ('corporate_actions', r'dividend|allotment|分红|分配|增发|配股'),
             ('financial_statements', r'FS_|FRDT|finance|financial|利润|负债|现金流|财务|业绩|费用|存货|应收|应付|投资收益|政府补助|无形资产|固定资产|减值|非经常|税费|债权债务'),
             ('stock_intraday', r'bar1m|分钟'), ('stock_daily', r'bar1d|Dalyr|CNSP|日回报|日行情'),
             ('flows_valuation_other', r'.')]
    return next(label for label, pattern in rules if re.search(pattern, name, re.I))


def table_name(source, asset, member, catalog_member=None):
    path = PurePosixPath(member)
    if source == 'BigQuant' and len(path.parts) >= 3:
        return '/'.join(path.parts[:2])
    if catalog_member and catalog_member.get('family'):
        return catalog_member['family']
    stem = path.stem
    if source == 'CSMAR':
        return re.sub(r'\d+$', '', stem)
    if source == 'CNRDS':
        return re.sub(r'(?:[-_]?(?:19|20)\d{2})?(?:[-_]\d+)?$', '', stem)
    return stem


def pdf_info(path):
    reader = PdfReader(path)
    if reader.is_encrypted:
        return {'status': 'ENCRYPTED', 'reason': 'PDF_PASSWORD_REQUIRED', 'text_status': 'NOT_RUN'}
    texts = [page.extract_text() or '' for page in reader.pages]
    text = '\n'.join(texts)
    return {'status': 'ACCESSIBLE', 'pages': len(texts), 'text_characters': len(text),
            'text_pages': sum(bool(t.strip()) for t in texts),
            'text_status': 'OBSERVED' if text.strip() else 'NOT_RUN_NO_TEXT_LAYER',
            'outline_entries': len(reader.outline),
            'definition_topics': sorted({w for w in ['字段', '单位', '版本', '覆盖', '日期', '财务', '股票', '定义', '修订'] if w in text}),
            'unit_mentions': sorted(set(re.findall(r'(?:单位[：:]\s*)([^\s，。；;]{1,24})', text)))[:40],
            'year_mentions': sorted(set(re.findall(r'\b(?:19|20)\d{2}\b', text))),
            'semantic_scope': 'DOCUMENT_TEXT_ONLY_NOT_OBSERVATION_OR_PIT_EVIDENCE'}


def directory_listing(archive):
    return [{'member': i.filename, 'bytes': i.file_size, 'crc32': f'{i.CRC:08x}',
             'compressed_bytes': i.compress_size, 'encrypted': bool(i.flag_bits & 1)}
            for i in archive.infolist() if not i.is_dir()]


def old_directory_hash(listing):
    return sha(json.dumps(listing, sort_keys=True, ensure_ascii=False).encode())


def failure(error):
    if isinstance(error, PermissionError):
        return 'UNREADABLE', 'PERMISSION_DENIED'
    if isinstance(error, FileNotFoundError):
        return 'MISSING', 'FILE_NOT_FOUND'
    if isinstance(error, (zipfile.BadZipFile, EOFError)):
        return 'CORRUPTED', type(error).__name__
    return 'UNREADABLE', type(error).__name__


def inspect(source, relative, path):
    file = {'source': source, 'asset': relative, 'status': 'NOT_INSPECTED', 'evidence': 'NOT_RUN',
            'payload_integrity': 'NOT_RUN', 'reason': '', 'sha256': '', 'members': 0}
    members, metadata = [], {}
    try:
        stat = path.stat()
        file.update(bytes=stat.st_size, extension=path.suffix.lower())
        with path.open('rb') as stream:
            header = stream.read(16)
            stream.seek(0)
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        file.update(sha256=digest, actual_format=format_of(header), header_hex=header.hex(),
                    extension_matches=path.suffix.lower() == {'ZIP': '.zip', '7Z': '.7z', 'PDF': '.pdf'}.get(format_of(header)),
                    evidence='OBSERVED')
        if file['actual_format'] == 'ZIP':
            with zipfile.ZipFile(path) as archive:
                listing = directory_listing(archive)
                file.update(directory_sha256=old_directory_hash(listing), members=len(listing),
                            directory_status='DIRECTORY_VERIFIED', status='ACCESSIBLE')
                infos = [i for i in archive.infolist() if not i.is_dir()]
                for info, item in zip(infos, listing):
                    row = dict(source=source, asset=relative, **item, format=PurePosixPath(info.filename).suffix.lower(),
                               compression=info.compress_type, inspection='DIRECTORY_VERIFIED', evidence='OBSERVED',
                               content_evidence='NOT_RUN', reason='', payload_sha256='', payload_integrity='NOT_RUN',
                               read_method='ZIP_MEMBER_STREAM', date_hint=';'.join(sorted(set(re.findall(r'(?:19|20)\d{2}', info.filename)))),
                               category=category(relative + '/' + info.filename))
                    if info.flag_bits & 1:
                        row.update(inspection='UNREADABLE', content_evidence='FAILED', reason='MEMBER_ENCRYPTED')
                    elif info.file_size <= META_LIMIT and (info.filename.endswith(('.txt', '/schema.json', '.receipt.json'))):
                        try:
                            raw = archive.read(info)
                            row.update(inspection='PAYLOAD_VERIFIED', content_evidence='OBSERVED', payload_sha256=sha(raw), payload_integrity='CRC_VERIFIED')
                            if info.filename.endswith('.json'):
                                metadata[info.filename] = json.loads(raw)
                            else:
                                for encoding in ['utf-8-sig', 'gb18030']:
                                    try:
                                        metadata[info.filename] = {'dictionary_text': raw.decode(encoding)}
                                        break
                                    except UnicodeDecodeError:
                                        continue
                                else:
                                    row['reason'] = 'DICTIONARY_ENCODING_UNRESOLVED'
                        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as error:
                            row.update(inspection='UNREADABLE', content_evidence='FAILED', reason=type(error).__name__)
                    members.append(row)
                if any(i.flag_bits & 1 for i in infos):
                    file.update(status='ENCRYPTED', reason='ONE_OR_MORE_ENCRYPTED_MEMBERS')
                failed = [m for m in members if m['content_evidence'] == 'FAILED' and m['reason'] != 'MEMBER_ENCRYPTED']
                if failed:
                    file.update(status='CORRUPTED', reason='METADATA_PAYLOAD_READ_FAILED')
        elif file['actual_format'] == '7Z':
            import py7zr
            with py7zr.SevenZipFile(path) as archive:
                if archive.needs_password():
                    file.update(status='ENCRYPTED', reason='ARCHIVE_PASSWORD_REQUIRED')
                else:
                    archive_info = archive.archiveinfo()
                    file.update(status='ACCESSIBLE', directory_status='DIRECTORY_VERIFIED', solid=archive_info.solid)
                    for item in archive.list():
                        if item.is_directory:
                            continue
                        members.append(dict(source=source, asset=relative, member=item.filename, bytes=item.uncompressed,
                                            compressed_bytes=item.compressed, crc32=f'{item.crc32:08x}' if item.crc32 is not None else '',
                                            format=PurePosixPath(item.filename).suffix.lower(), compression=archive_info.method_names,
                                            inspection='DIRECTORY_VERIFIED', evidence='OBSERVED', content_evidence='NOT_RUN',
                                            payload_integrity='NOT_RUN', payload_sha256='', reason='', encrypted=False,
                                            read_method='7Z_SOLID_SINGLE_ARCHIVE_TASK', date_hint=';'.join(sorted(set(re.findall(r'(?:19|20)\d{2}', item.filename)))),
                                            category=category(relative + '/' + item.filename)))
                    file['members'] = len(members)
        elif file['actual_format'] == 'PDF':
            file.update(pdf_info(path))
            file['payload_integrity'] = 'STRUCTURE_AND_TEXT_PARSED_NOT_RENDERED'
        else:
            file.update(status='UNREADABLE', reason='UNSUPPORTED_OR_INVALID_SIGNATURE')
    except Exception as error:
        # Parser failures are audit observations; never silently drop an asset.
        file.update(zip(['status', 'reason'], failure(error)))
        file['evidence'] = 'FAILED'
    return {'file': file, 'members': members, 'metadata': metadata}


def reconcile(roots, known):
    found = {}
    for source, root in roots.items():
        if not root.is_dir():
            raise FileNotFoundError('source root unavailable: ' + source)
        for path in sorted(root.rglob('*')):
            if path.is_file():
                found[source, path.relative_to(root).as_posix()] = path
    return {key: found.get(key, roots[key[0]] / key[1]) for key in sorted(set(found) | set(known))}


def aggregate_tables(members, metadata, catalogs, inherited):
    groups = defaultdict(list)
    for member in members:
        if member['format'] not in DATA_EXT:
            continue
        key = (member['source'], member['asset'], member['member'])
        cat = catalogs.get(key)
        name = table_name(*key, cat)
        member['logical_table'] = name
        groups[member['source'], name].append(member)
    # A schema-only export is still an identified logical table with zero shards.
    for (source, asset, name), value in metadata.items():
        if source == 'BigQuant' and name.endswith('/schema.json'):
            groups.setdefault((source, '/'.join(PurePosixPath(name).parts[:2])), [])
    tables = []
    for (source, name), parts in sorted(groups.items()):
        identities = [(p['source'], p['asset'], p['member']) for p in parts]
        old = [inherited[k] for k in identities if k in inherited]
        catalog = [catalogs[k] for k in identities if k in catalogs]
        schema = [value for (s, a, n), value in metadata.items() if s == source and n == name + '/schema.json']
        dictionaries = [{'member': n, 'decoded_utf8_text_sha256': sha(v['dictionary_text'].encode()),
                         'units': sorted(set(re.findall(r'单位[：:]\s*([^\s，。；;]{1,24})', v['dictionary_text'])))[:40],
                         'fields': re.findall(r'^([^\s\[：:]+)\[', v['dictionary_text'], re.M)}
                        for (s, a, n), v in metadata.items()
                        if s == source and a in {p['asset'] for p in parts} and 'dictionary_text' in v
                        and (source != 'CSMAR' or n.startswith(name + '['))]
        full = len(parts) > 0 and len(old) == len(parts) and all(x['full_rows'] for x in old)
        observed_dates = [(c.get('date_min'), c.get('date_max')) for c in catalog if c.get('profile_available')]
        hints = sorted({h for p in parts for h in p.get('date_hint', '').split(';') if h})
        receipts = [dict(asset=p['asset'], member=p['member'], **{k: v for k, v in metadata.get((source, p['asset'], p['member'] + '.receipt.json'), {}).items()
                         if k in ['table', 'date_column', 'window_start', 'window_end', 'rows', 'bytes', 'sha256', 'exported_at_utc', 'origin']}) for p in parts
                    if (source, p['asset'], p['member'] + '.receipt.json') in metadata]
        row = dict(source=source, logical_table=name, category=category(name + ' ' + ' '.join(p['asset'] for p in parts)),
                   identity_basis='ACTUAL_SCHEMA_PATH' if schema else 'CATALOG_FAMILY_AND_MEMBER_NAMES' if catalog else 'MEMBER_NAME_GROUPING_CANDIDATE',
                   sheet_discovery='INHERITED_CATALOG' if catalog else 'NOT_RUN_WORKBOOK_SHEETS' if any(p['format'] == '.xlsx' for p in parts) else 'NOT_APPLICABLE',
                   partitions=len(parts), assets=sorted({p['asset'] for p in parts}),
                   distribution=[{'asset': p['asset'], 'member': p['member']} for p in parts],
                   schema=schema, dictionary_fields=dictionaries, receipt_metadata=receipts,
                   receipt_window_start=min((r['window_start'] for r in receipts if r.get('window_start')), default='UNKNOWN'),
                   receipt_window_end=max((r['window_end'] for r in receipts if r.get('window_end')), default='UNKNOWN'),
                   receipt_window_semantics='EXPORT_QUERY_CLAIM_NOT_ACTUAL_RECORD_RANGE',
                   catalog_schemas=[c.get('schemas', {}) for c in catalog if c.get('schemas')],
                   field_source='CURRENT_SCHEMA_OR_DICTIONARY_AND_INHERITED_CATALOG_NOT_ROW_VALIDATION',
                   date_min=min((x[0] for x in observed_dates if x[0]), default='UNKNOWN'),
                   date_max=max((x[1] for x in observed_dates if x[1]), default='UNKNOWN'), date_hints=hints,
                   date_scope='INHERITED_CATALOG_OBSERVATIONS' if observed_dates else 'MEMBER_NAME_HINT_ONLY',
                   candidate_primary_key='instrument,date' if source == 'BigQuant' and 'bar1d' in name else 'Stkcd,Trddt' if name == 'TRDNEW_Dalyr' else 'Scode,Trddt' if '日回报率' in name else 'UNKNOWN',
                   candidate_key_status='NOT_CERTIFIED', current_data_payloads_opened=0,
                   inherited_content_partitions=len(old), inherited_full_row_partitions=sum(x['full_rows'] for x in old),
                   full_table_row_scan='INHERITED_VERIFIED' if full else 'NOT_RUN',
                   content_status='INHERITED_VERIFIED' if old else 'NOT_RUN',
                   evidence='INHERITED_VERIFIED' if old else 'METADATA_ONLY',
                   remaining_content_partitions=len(parts) - len(old),
                   evidence_refs=sorted({x['reference'] for x in old}))
        tables.append(row)
    return tables
