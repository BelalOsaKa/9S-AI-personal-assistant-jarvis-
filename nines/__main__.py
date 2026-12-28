import os
import sys
from pathlib import Path


def log_to_file() -> None:
    """The app starts 9S with --log: there is no window, so print to data/9s.log instead.

    This runs before anything else is loaded, so even a missing package ends up in the log.
    """
    path = Path(os.getenv("DATA_DIR") or Path(__file__).resolve().parent.parent / "data") / "9s.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    big = path.exists() and path.stat().st_size > 2_000_000
    sys.stdout = sys.stderr = open(path, "w" if big else "a", encoding="utf-8", buffering=1)


if __name__ == "__main__":
    if "--log" in sys.argv:
        log_to_file()
    if "--backup" in sys.argv or "--restore" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        from .backup import main as backup
        sys.exit(backup(sys.argv[1:]))
    if "--check-google" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        from .check import main
    elif "--exam" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        from .exam import main
    elif "--check-claude" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        from .check import claude_main as main
    else:
        from .web import main

    main()
