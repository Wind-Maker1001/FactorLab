"""Reuse xdist loadscope with module-local work units and explicit node splits."""
from xdist.scheduler.loadscope import LoadScopeScheduling


class ModuleScheduling(LoadScopeScheduling):
    def __init__(self, config, log=None):
        super().__init__(config, log)
        self.split_modules = frozenset(config.getoption('--current-split-module', default=()))

    def _split_scope(self, nodeid):
        module = nodeid.split('::')[0]
        return nodeid if module in self.split_modules else module
