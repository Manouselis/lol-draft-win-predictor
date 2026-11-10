"""Fixed player entry point for the downloadable Windows build."""
import ctypes
import sys
import traceback

from loldraft.config import private_state_dir
from loldraft.desktop import main


if __name__ == "__main__":
    try:
        main(inference_only=True)
    except Exception:
        if not getattr(sys, "frozen", False):
            raise
        try:
            logs = private_state_dir("LeagueDraftLabPlayer") / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            with (logs / "launcher.log").open("a", encoding="utf-8") as output:
                traceback.print_exc(file=output)
        except OSError:
            pass
        if "--no-browser" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(
                None, "League Draft Lab Player could not start. Extract the whole folder and close any other copy.",
                "League Draft Lab Player", 0x10,
            )
        raise SystemExit(1) from None
