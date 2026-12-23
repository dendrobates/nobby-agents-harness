# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby-desktop: the graphical interface for agents on one machine (docs/design/desktop.md).

A client of the nobby command. It imports nothing of nobby_harness: client.py runs
/usr/bin/nobby with --json, documents.py turns a document into what a view shows, and app.py
is the window.
"""
__version__ = '0.8.6.1'
