"""What Asta learns while it's tested stays out of your own data."""
import atexit, os, shutil, tempfile

os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="asta-tests-"); atexit.register(shutil.rmtree, os.environ["XDG_DATA_HOME"], True)
