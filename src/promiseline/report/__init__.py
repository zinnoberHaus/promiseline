"""The local report: one self-contained HTML file. No network requests, no tracking."""
from __future__ import annotations

from promiseline.report.build import build_data, render, write  # noqa: F401
