"""Builds the one part of gnucash-plaintext written in C: the library that opens a book quickly on GnuCash below 5.7 (Q-061).

Everything else about the package is declared in `pyproject.toml`; this file
only adds the library, which `pyproject.toml` cannot declare on the setuptools
that Python 3.7 installs.

The library is optional, and gnucash-plaintext does everything without it:

- it is built on Linux only, because it works by coming before GLib in the
  order the dynamic linker searches, which is how Linux loads libraries;
- a build that fails, for want of a C compiler or for any other reason, is
  reported and the install goes on (`optional=True`);
- `GNUCASH_PLAINTEXT_FAST_OPEN=off` while installing builds no library at all.
"""
import os
import sys

from setuptools import Extension, setup


def _the_fast_open_library():
    if not sys.platform.startswith('linux'):
        return []
    if os.environ.get('GNUCASH_PLAINTEXT_FAST_OPEN', '').strip().lower() == 'off':
        return []
    # A module of its own, outside every package `pyproject.toml` ships. An
    # editable install builds it into the source tree, and a library built
    # there inside a package would be copied into the next wheel built from
    # that tree as the package's data — a library for another Python, or one
    # built with the switch off.
    return [Extension('_gnucash_plaintext_fast_open',
                      sources=['infrastructure/gnucash/fast_open.c'],
                      libraries=['dl', 'pthread'],
                      optional=True)]


setup(ext_modules=_the_fast_open_library())
