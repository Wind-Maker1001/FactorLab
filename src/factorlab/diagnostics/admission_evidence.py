from __future__ import annotations
import json

def key_status(row, partial=False):
    if int(row['conflicting_keys']) > 0:
        return 'KEY_CONFLICT_OBSERVED'
    if partial:
        return 'NOT_ASSESSED'
    if json.loads(row['candidate_key_variants']):
        return 'CANDIDATE_KEY_EXACT'
    return 'KEY_CONTRACT_UNKNOWN'


def table_observation(table, quality, key, *, columnar=False):
    """Keep actual content reads separate from inherited bounded observations."""
    discovered = int(table['partitions'])
    scanned = int(quality['full_content_partitions'] if columnar else quality['read_partitions'])
    status = 'FULL_CONTENT_SCANNED' if scanned == discovered else 'PARTIAL_CONTENT_SCANNED'
    ks = key['status'] if columnar else key_status(key, status != 'FULL_CONTENT_SCANNED')
    blockers = [ks] if ks in {'KEY_CONFLICT_OBSERVED', 'KEY_CHECK_BLOCKED_RESOURCE', 'KEY_CONTRACT_UNKNOWN', 'NOT_ASSESSED'} else []
    blockers += ['BUSINESS_KEY_NOT_CERTIFIED', 'SEMANTICS_NOT_CERTIFIED', 'PIT_UNVERIFIED', 'HFQ_UNVERIFIED']
    if status != 'FULL_CONTENT_SCANNED':
        blockers.append('HISTORICAL_ALL_FIELD_COVERAGE_UNKNOWN')
    return dict(source=table['source'], logical_table=table['logical_table'], record_scope='TABLE',
        partitions_discovered=discovered, partitions_content_scanned=scanned,
        partitions_inherited_limited=discovered-scanned, content_status=status, key_status=ks,
        business_key_contract='NOT_CONFIRMED', semantic_status='NOT_ASSESSED',
        pit_status='PIT_UNVERIFIED', hfq_status='HFQ_UNVERIFIED',
        actual_scanned_rows=quality['rows'] if columnar else quality['readable_scanned_rows'],
        inherited_evidence_rows='' if columnar else quality['inherited_selected_rows'],
        total_physical_rows=quality['rows'] if columnar else quality['physical_data_rows'],
        unscanned_rows='', research_admission='CONDITIONALLY_USABLE', blockers=';'.join(blockers))
