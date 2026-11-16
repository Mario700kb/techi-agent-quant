"""Shared platform markers (R5-D P1-1). The Linux host tools (deploy/, tools/release) are tested
on every OS where the behaviour is portable; only POSIX-specific checks are skipped on Windows."""

from __future__ import annotations

import os
import sys

import pytest

POSIX = os.name == "posix"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes / owners")
posix_shell = pytest.mark.skipif(sys.platform == "win32",
                                 reason="Linux host shell script (Git Bash semantics differ)")  # fmt: skip
