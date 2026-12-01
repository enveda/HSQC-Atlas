"""HSQC-Atlas.

Shared code of the HSQC-Atlas analysis. The analysis itself lives in the numbered notebooks under ``notebooks/``,
grouped into phase directories (``1_<stage>/``, ``2_<stage>/`` ...); this package holds everything they have in common:

``hsqc_atlas.constants``
    Every configuration constant used by the pipeline: filesystem layout, counting rules and figure style.

``hsqc_atlas.utils``
    Reusable helpers: data readers, annotation look-ups, charts, figure style and saving.

``hsqc_atlas.model``
    The structure model (CLI ``hsqc-model``); needs the ``model`` extra (PyTorch).
"""

__all__ = ["constants", "utils"]
