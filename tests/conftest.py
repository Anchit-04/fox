import atexit
import os
import shutil
import tempfile

_home = tempfile.mkdtemp(prefix="fox-tests-")
os.environ["FOX_HOME"] = _home
atexit.register(shutil.rmtree, _home, ignore_errors=True)
