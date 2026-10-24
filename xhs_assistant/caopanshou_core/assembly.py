"""Explicit dependency composition. No construction on import or GUI startup.

The production entry gate still applies; this factory alone does not authorize
connecting to a real environment. Tests supply every effectful dependency.
"""
from .bit_api import BitAPI
from .connection_attempt import PageConnector
from .lifecycle import WindowLifecycle
from .page_actions import PageActions
from .products import ProductActions
from .pipeline import PublishPipeline


def assemble(*, post, options_factory, page_factory, actions_factory, keys,
             geometry, size, location, sleep, randint, uniform, choice,
             warning, simulated, diagnostics=None, arrange_window=True, foreground=None):
    api = BitAPI(post=post, sleep=sleep, randint=randint)
    connector = PageConnector(open_browser=api.open, options_factory=options_factory,
                              page_factory=page_factory, sleep=sleep, randint=randint)
    lifecycle = WindowLifecycle(lookup=api.lookup, connect=connector,
        geometry=geometry, size=size, location=location, warning=warning, arrange_window=arrange_window,foreground=foreground)
    def fields(tab, boundary):
        tab.mactions = actions_factory(tab)
        return PageActions(tab, keys=keys, sleep=sleep, uniform=uniform,
                           choice=choice, boundary=boundary)
    return PublishPipeline(lifecycle, fields, ProductActions, simulated=simulated,
                           check_alive=api.alive, diagnostics=diagnostics)
