"""Reusable helpers for the HSQC-Atlas notebooks.

``plotting``    manuscript figure style and PNG saving
``nmr_sets``    one full-InChIKey set per external NMR source (experimental / predicted, HSQC flag)
``upset``       UpSet plot in the kit style (top N intersections, or all in wrapped strips)
"""

from . import nmr_sets, plotting, upset

__all__ = ["nmr_sets", "plotting", "upset"]
