"""Residual battery health. PRD phase two.

A state-of-health estimate for a used pack, from a single discharge log.

Two constraints shape everything here, and both come from the business case
rather than from the maths.

**No full capacity test.** Grading a returned pack by running it flat and
measuring the Ah takes hours per pack. A buyer sorting second-life stock needs
an answer from whatever the BMS already logged, so every feature is taken from
one ordinary discharge.

**No known history.** A pack coming back from an e-rickshaw fleet does not
arrive with its cycle count. So the headline model is trained *without* cycle
index as a feature - see `train.py` for what including it would do, which is
flatter me and fail in the field.
"""

from .features import FEATURE_NAMES, extract_features
from .log_reader import DischargeLog, LogUnreadable, read_log
from .model import Estimate, HealthModel, ModelUnavailable, estimate, grade, load_model

__all__ = [
    "FEATURE_NAMES",
    "extract_features",
    "DischargeLog",
    "LogUnreadable",
    "read_log",
    "Estimate",
    "HealthModel",
    "ModelUnavailable",
    "estimate",
    "load_model",
    "grade",
]
