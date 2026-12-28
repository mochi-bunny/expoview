"""Runs the bundled engine. Started by the extension as `python -I -B run.py <arguments>`.

-I keeps the user's project and environment off the import path, so a project file named like a
standard module cannot be loaded by mistake.
"""

import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
# Downloaded packages, when needed: the Anthropic SDK and support for other languages.
extra = [p for p in os.environ.pop("REVSURF_PACKAGES", "").split(os.pathsep) if p]
sys.path[:0] = [str(here / "engine"), str(here / "vendor"), *extra]

from revsurf.cli import main  # noqa: E402

sys.exit(main())
