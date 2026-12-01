"""Every configuration constant used by the HSQC-Atlas pipeline.

Split by topic so a notebook imports only what it needs, e.g.:

``paths``             repository layout: ``ROOT``, every data/output directory
``figures``           typography, resolution and output formats
``hsqc_atlas``        HSQC-Atlas v1 and the rules for counting it (routes, HSQC level, structures)
``external_nmr_dbs``  the external NMR databases of the overlap comparison (pinned versions)

Import either the module or the name directly::

    from hsqc_atlas.constants import paths, DPI
    from hsqc_atlas.constants.paths import ROOT, OUTPUT
"""

from __future__ import annotations

from . import external_nmr_dbs, figures, hsqc_atlas, paths
from .external_nmr_dbs import *  # noqa: F401,F403
from .figures import *  # noqa: F401,F403
from .hsqc_atlas import *  # noqa: F401,F403
from .paths import *  # noqa: F401,F403

__all__ = ["external_nmr_dbs", "figures", "hsqc_atlas", "paths"]
__all__ += [
    name
    for module in (paths, figures, hsqc_atlas, external_nmr_dbs)
    for name in vars(module)
    if not name.startswith("_")
]
