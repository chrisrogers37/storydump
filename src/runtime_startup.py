"""Final refusal for production process entry points after startup cleanup."""

import os
from typing import NoReturn


def exit_for_unverified_role(failure: RuntimeError) -> NoReturn:
    # asyncio.run joins the default executor, including any OS resolver still
    # waiting during checkout. A rejected startup has no serving work to drain.
    # The application factories and embedded lifespans keep raising normally.
    try:
        os.write(
            2,
            f"FATAL: Database role check failed ({failure}). Refusing to boot.\n".encode(),
        )
    finally:
        os._exit(2)
