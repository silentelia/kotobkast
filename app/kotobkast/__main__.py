"""Allow python3 -m kotobkast to start the app."""

import sys

from .main import main

if __name__ == "__main__":
    sys.exit(main())
