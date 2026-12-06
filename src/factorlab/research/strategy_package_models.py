"""Existing prediction lineage at the generic StrategyPackage reference boundary."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

from factorlab.dataset.identity import json_hash
from factorlab.models.receipts import PredictionReceipt, utc
from factorlab.models.rolling import RollingDefinition, RollingResult, assemble_rolling


# Frozen model identity is distinct from publication-specific receipt identity.
MODEL_FIELDS = ('model_id', 'implementation_id', 'artifact_id', 'training_data_id',
                'feature_id', 'preprocessor_id', 'input_geometry_id', 'training_cutoff',
                'max_label_exit', 'selection_used', 'selection_label_exit')


@dataclass(frozen=True)
class ReceiptInput:
    """A trusted receipt pin and its separately frozen existing-model identity.

    ``model_identity`` contains exactly MODEL_FIELDS from PredictionProvenance.
    Optional bundles are trusted local artifacts; bundle_id pins content_sha256.
    Receipt artifact_id must use that same existing bundle content namespace.
    """
    path: str
    receipt_id: str
    model_identity: dict
    bundle_path: str | None = None
    bundle_id: str | None = None
    data_store_path: str | None = None

    def load(self):
        receipt = PredictionReceipt.load(self.path, expected_id=self.receipt_id)
        actual = asdict(receipt.provenance)
        if set(self.model_identity) != set(MODEL_FIELDS) or any(
                actual[name] != self.model_identity[name] for name in MODEL_FIELDS):
            raise ValueError('Frozen model identity differs from receipt provenance')
        if (self.bundle_path is None) != (self.bundle_id is None):
            raise ValueError('Bundle path and pinned bundle identity required together')
        if self.bundle_path is not None:
            from factorlab.forward.model_bundle import load_model_bundle
            bundle = load_model_bundle(Path(self.bundle_path))
            if (bundle.metadata['content_sha256'] != self.bundle_id
                    or actual['artifact_id'] != self.bundle_id):
                raise ValueError('Frozen bundle identity differs from receipt artifact')
        if self.data_store_path is not None:
            from factorlab.research.data_versions import DataVersionStore
            manifest = DataVersionStore(self.data_store_path).manifest(actual['training_data_id'])
            if manifest['version_id'] != actual['training_data_id']:
                raise ValueError('Frozen training data identity differs from DataVersionStore')
        return receipt


@dataclass(frozen=True)
class ModelReferences:
    references: dict
    rolling: RollingResult


def assemble_model_references(inputs: tuple[ReceiptInput, ...], *, definition: RollingDefinition,
                              decisions: pd.DataFrame, expected_universe: pd.DataFrame,
                              effective_at: dict[str, str] | None = None) -> ModelReferences:
    """Admit existing receipts, then expose only AVAILABLE selected predictions.

    effective_at maps civil target dates to explicit reference-effective UTC
    clocks (not an invented session timezone). When omitted, each target's
    reference effective clock is min(target_date_utc_midnight, known_at) so
    causal pre-session publications remain admissible while payload.date keeps
    the exact civil target session. It must never exceed knowledge time.
    Save ``references`` as the existing reference_observations JSON logical input;
    retain rolling.candidates and rolling.coverage as audit artifacts. No result
    here constitutes independent prospective evidence.
    """
    receipts = tuple(item.load() for item in inputs)
    result = assemble_rolling(receipts, definition=definition, decisions=decisions,
                              expected_universe=expected_universe)
    provenance = {receipt.receipt_id: asdict(receipt.provenance) for receipt in receipts}
    references = {symbol: {'prediction': []} for symbol in sorted(set(expected_universe.symbol))}
    selected = result.candidates.loc[result.candidates.selected].set_index(['date', 'receipt_id'])
    for row in result.predictions.itertuples(index=False):
        if row.status != 'AVAILABLE':
            continue
        known = utc(selected.loc[(row.date, row.receipt_id), 'effective_available_at'])
        if effective_at is not None:
            effective = utc(effective_at[row.date.date().isoformat()])
        else:
            target_utc = pd.Timestamp(row.date).tz_localize('UTC')
            effective = min(target_utc, known)
        if effective > known:
            raise ValueError('Reference effective_at exceeds admitted knowledge time')
        p = provenance[row.receipt_id]
        references[row.symbol]['prediction'].append(dict(
            observed_at=known.isoformat(), effective_at=effective.isoformat(),
            source=row.receipt_id, payload=dict(
                symbol=row.symbol, date=row.date.date().isoformat(), score=row.score,
                known_at=known.isoformat(), provenance=dict(
                    receipt_id=row.receipt_id, source_ids=list(row.source_ids),
                    clock_mode=definition.mode, **p),
                generated_at=None if pd.isna(row.generated_at) else row.generated_at.isoformat(),
                available_at=None if pd.isna(row.available_at) else row.available_at.isoformat(),
                replay_available_at=None if pd.isna(row.replay_available_at) else row.replay_available_at.isoformat())))
    for streams in references.values():
        streams['prediction'].sort(key=lambda item: (item['payload']['date'], item['observed_at'], item['effective_at']))
    return ModelReferences(references, result)


def freeze_and_register(*, contract_path, observation_contract, replay_definition,
                        maintenance_configuration, store, root, now, events=(),
                        cpu=1, memory_mb=1024):
    """Freeze research identities and materialize existing maintenance state only.

    The caller supplies a complete existing prospective observation contract and
    maintenance configuration. Registration records WAITING nodes, never executes
    a handler or launches an official strategy. Evidence qualification remains
    owned by prospective handlers/qualify_evidence, not this registration.
    """
    from factorlab.experiments.maintenance import Coordinator, Registry, validate_contract
    from factorlab.experiments import maintenance_prospective
    from factorlab.forward.prospective import save_contract

    observations = maintenance_configuration.get('observation')
    if not observations:
        raise ValueError('Maintenance observation binding is required')
    for observation in observations.values():
        paths = observation['protocol_path']
        paths = paths.values() if isinstance(paths, dict) else (paths,)
        if any(Path(path).resolve() != Path(contract_path).resolve() for path in paths):
            raise ValueError('Maintenance observation must use this frozen contract')
    registry = Registry()
    maintenance_prospective.register(
        registry, publication_root=maintenance_configuration['publication_root'])
    maintenance = validate_contract(maintenance_prospective.build_contract(
        maintenance_configuration), registry)
    binding = dict(replay_definition=replay_definition,
                   maintenance_configuration=maintenance_configuration)
    frozen = dict(observation_contract, strategy_package_research=binding)
    if observation_contract['strategy_id'] != replay_definition['package_id']:
        raise ValueError('Frozen strategy identity differs from package')
    contract_id = save_contract(contract_path, frozen)
    maintenance['id'] += ':' + contract_id
    coordinator = Coordinator(store, registry, root, cpu=cpu, memory_mb=memory_mb)
    key = coordinator.materialize(maintenance, utc(now).to_pydatetime(), events)
    return dict(contract_id=contract_id, definition_id=json_hash(replay_definition),
                maintenance_key=key, coordinator=coordinator, maintenance_contract=maintenance)
