"""Immutable publication of optional native compiler outputs."""
from pathlib import Path
import tempfile
from collections.abc import Callable


def publish_native(target: Path, build: Callable[[Path], None]) -> None:
    """Build privately and publish without replacing an existing cache entry.

    Concurrent builders may finish independently; only the first publication
    wins. Build and filesystem failures other than that race propagate.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        output = Path(temporary) / target.name
        build(output)
        try:
            target.hardlink_to(output)
        except FileExistsError:
            pass
