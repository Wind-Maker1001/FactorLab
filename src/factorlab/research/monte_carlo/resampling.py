"""Time-index resampling; columns always share a draw of calendar slots."""

import numpy as np


STATIONARY_RNG = "stationary-v1/PCG64/SeedSequence(seed, spawn_key=(path_id,))"


def stationary_indices(n_observations, n_steps, n_paths, *, mean_block_length,
                       seed, first_path=0):
    """Return (steps, paths) circular stationary-bootstrap time indices.

    Independent restart indicators have probability 1 / mean_block_length.
    Consequently block lengths are Geometric(p) on {1, 2, ...}, including
    latent restarts that happen to pick the next consecutive historical row.
    The final block is censored at the requested horizon. Path identity, not
    batch shape or worker identity, determines the PCG64 random stream.
    """
    for name, value in (("n_observations", n_observations), ("n_steps", n_steps),
                        ("n_paths", n_paths)):
        if type(value) is not int or value < 1:
            raise ValueError(name + " must be a positive integer")
    if (isinstance(mean_block_length, (bool, np.bool_))
            or not isinstance(mean_block_length, (int, float, np.integer, np.floating))
            or not np.isfinite(mean_block_length) or mean_block_length < 1):
        raise ValueError("mean_block_length must be finite and at least one")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("seed must be in [0, 2**32)")
    if type(first_path) is not int or first_path < 0:
        raise ValueError("first_path must be a nonnegative integer")
    indices = np.empty((n_steps, n_paths), dtype=np.int64)
    offsets = np.arange(n_steps)
    for column, path_id in enumerate(range(first_path, first_path + n_paths)):
        rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(path_id,))))
        restart = rng.random(n_steps) < 1.0 / mean_block_length
        restart[0] = True
        last = np.maximum.accumulate(np.where(restart, offsets, 0))
        starts = rng.integers(n_observations, size=n_steps)
        indices[:, column] = (starts[last] + offsets - last) % n_observations
    return indices
