"""Fold-local combinations of validation-locked cross-sectional factors."""
import pandas as pd

from factorlab.models.ridge import RidgeResearchModel
from factorlab.research.cross_sectional_study import window_labels


def combine_scores(scores, selected, fold, labels, *, method, alpha=1.):
    """Fit only mature training outcomes; missing constituent scores stay missing.

    The decorrelated combination consumes the already decorrelated validation
    lock. It does not estimate a second correlation filter on test observations.
    """
    if method not in ('equal_score', 'train_ic_weighted', 'decorrelated_equal', 'ridge'):
        raise ValueError('unknown combination method')
    if not selected:
        raise ValueError('combination requires validation-locked factors')
    components = {item['id']: scores[item['score']]*item['direction'] for item in selected}
    features = pd.concat({name: value.stack(future_stack=True) for name, value in components.items()}, axis=1)
    complete = features.notna().all(axis=1)
    result = pd.Series(float('nan'), index=features.index, dtype=float)
    metadata = dict(method=method, factors=list(components), training_window=fold['train'])
    if method == 'ridge':
        # Every component predicts the same one-day return, rather than mixing
        # incomparable labels from its screening horizon.
        training_labels = window_labels(labels, fold['train'], 1).stack(future_stack=True)
        target = training_labels.reindex(features.index)
        fit_rows = complete & target.notna()
        model = RidgeResearchModel(alpha=alpha, random_seed=1105)
        model.fit(features.loc[fit_rows], target.loc[fit_rows])
        result.loc[complete] = model.predict(features.loc[complete])
        metadata['coefficients'] = model.coefficients.to_dict()
        metadata['training_observations'] = int(fit_rows.sum())
        metadata['label_horizon_days'] = 1
    else:
        weights = pd.Series({item['id']: abs(item['train_rank_ic'])
                             if method == 'train_ic_weighted' else 1.
                             for item in selected})
        weights /= weights.sum()
        result.loc[complete] = features.loc[complete].mul(weights).sum(axis=1)
        metadata['weights'] = weights.to_dict()
    return result.unstack().reindex_like(next(iter(components.values()))), metadata
