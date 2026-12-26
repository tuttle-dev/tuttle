"""Build the macOS helper for calendars and contacts into dist/, where electron-builder picks it up for Tuttle.app."""

import shutil
from pathlib import Path

from tuttle.macos_helper import HELPER_NAME, build_helper


def main() -> None:
    """Replace the helper of an earlier build by a new one."""
    app = Path(__file__).resolve().parent.parent / "dist" / HELPER_NAME
    shutil.rmtree(app, ignore_errors=True)
    build_helper(app)
    print(f"Built {app}")


if __name__ == "__main__":
    main()
