"""Final refusal for production process entry points after startup cleanup."""

import os
from typing import NoReturn


def exit_for_unverified_role() -> NoReturn:
    # asyncio.run joins the default executor, including any OS resolver still
    # waiting during checkout. A rejected startup has no serving work to drain.
    # The application factories and embedded lifespans keep raising normally.
    try:
        os.write(2, b"FATAL: Database role check failed. Refusing to boot.\n")
    finally:
        os._exit(2)
