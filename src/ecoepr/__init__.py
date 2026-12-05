"""EcoEPR - defensible EPR reconciliation for Indian battery producers.

Local-first by design. Nothing in this package opens a network socket.
"""

__version__ = "0.1.0"

# Bump whenever rule semantics change, so an old ReconciliationRun stays
# reproducible and interpretable. Stored on every run.
METHOD_VERSION = "1.0.0"
