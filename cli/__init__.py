"""The CLI package.

Before anything else, the library that opens a book quickly on GnuCash below
5.7 is loaded, because it must be loaded before GnuCash is
(`load_the_fast_open_library` in `infrastructure/gnucash/engine.py`). Python
runs this file before any other module of the CLI.
"""
from infrastructure.gnucash.engine import load_the_fast_open_library

load_the_fast_open_library()
