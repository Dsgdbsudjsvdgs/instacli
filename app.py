import os
os.umask(0o077)
import sys
import legacy
if __name__ == '__main__':
    try:
        legacy.main()
    except (ValueError, OSError, RuntimeError, TimeoutError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)