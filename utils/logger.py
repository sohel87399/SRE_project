"""
Structured logger for the outreach pipeline.
Uses Python's standard logging with a clean, readable format.
"""

import logging
import sys


_FMT = "%(asctime)s  %(levelname)-8s  %(name)s — %(message)s"
_DATE = "%H:%M:%S"


def get_logger(name: str) -> logging.Logger:
    """
    Return a named logger that writes to stdout.
    All loggers share the same format; the root handler is added only once.
    """
    logger = logging.getLogger(name)

    if not logging.getLogger().handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(_FMT, datefmt=_DATE))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

    return logger
