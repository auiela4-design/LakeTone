"""Test-only temporary files. Never relax ACL handling on real application files."""
from contextlib import contextmanager
import os
from pathlib import Path
from unittest.mock import patch

import targets as t


@contextmanager
def fixture_folder():
    with t.temporary_folder() as root:
        replace=t.replace_existing

        def replace_fixture(path, name):
            if not path.resolve().is_relative_to(root) or Path(name).resolve().parent!=path.resolve().parent:
                raise AssertionError("unexpected write outside test folder")
            try:
                replace(path,name)
            except PermissionError as exc:
                # Restricted tokens can write a fixture but cannot restore its ACL.
                if exc.winerror!=5:
                    raise
                os.replace(name,path)

        with patch.object(t,"replace_existing",replace_fixture):
            yield root
