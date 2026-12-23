#!/usr/bin/env python3
# Compatibility: retain the documented path until a release announces retirement.
# Owner: prompt-engineering maintainers.
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    from prompt_lint import main

    raise SystemExit(main())
