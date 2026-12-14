import sys

from .cli import main

if __name__ == "__main__":   # required on Windows, where worker processes re-import this module
    sys.exit(main())
