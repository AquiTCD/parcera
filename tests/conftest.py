"""Keeps the test run away from the developer's real app data.

Importing run_server builds a live server, which resets the conversation
database and records into it.
"""
import os
import tempfile

import core.platform_utils

_APP_DATA = tempfile.mkdtemp(prefix="parcera-test-")

core.platform_utils.app_support_base = lambda app_name: os.path.join(_APP_DATA, app_name)
