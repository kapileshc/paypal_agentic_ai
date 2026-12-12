"""Resolve legacy flat imports and python -m commands to their grouped modules."""
from importlib import import_module
from importlib.util import spec_from_loader
import sys


_GROUPS = {
    "interfaces": "cli chat ui_run demo",
    "orchestration": "model_workflow workflow chat_capabilities",
    "catalog": "ingestion registry catalog_replay",
    "discovery": "retrieval tool_index routing_lab",
    "ai": "models knowledge",
    "adapters": "invoice_contracts invoice_send merchant_reads sales_report sandbox_auth",
    "evaluations": "evaluation agent_evaluation document_evaluation scale_evaluation ranking_metrics ragas_evaluation deepeval_evaluation",
}
_MOVED = {
    f"paypal_agent.{name}": f"paypal_agent.{group}.{name}"
    for group, names in _GROUPS.items() for name in names.split()
}


class _LegacyModules:
    def find_spec(self, fullname, path=None, target=None):
        if fullname in _MOVED:
            return spec_from_loader(fullname, self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        sys.modules[name] = import_module(_MOVED[name])

    def get_code(self, fullname):
        # runpy uses get_code directly for python -m, bypassing exec_module.
        source = f"import runpy\nrunpy.run_module({_MOVED[fullname]!r}, run_name='__main__', alter_sys=True)"
        return compile(source, f"<entry point {fullname}>", "exec")


legacy_modules = _LegacyModules()
