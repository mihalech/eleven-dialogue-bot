from __future__ import annotations

import os
import sys
import threading
import time

try:
    import msvcrt
except ImportError:
    msvcrt = None


def check_emergency_exit_key() -> None:
    if msvcrt is None:
        return

    while msvcrt.kbhit():
        key = msvcrt.getwch()

        if key.lower() == "q" or key == "\x1b":
            print("\n\n[STOP] Экстренный выход.")
            os._exit(130)


def show_waiting_progress(stop_event: threading.Event, label: str) -> None:
    started_at = time.monotonic()
    spinner = "|/-\\"
    index = 0

    while not stop_event.is_set():
        check_emergency_exit_key()

        elapsed = time.monotonic() - started_at
        sys.stdout.write(
            f"\r  {spinner[index % len(spinner)]} {label} | "
            f"ожидание ответа API: {elapsed:.1f} сек | "
            f"ESC/q — стоп"
        )
        sys.stdout.flush()

        index += 1
        time.sleep(0.25)

    elapsed = time.monotonic() - started_at
    sys.stdout.write(
        f"\r  ✓ {label} | ответ получен за {elapsed:.1f} сек{' ' * 30}\n"
    )
    sys.stdout.flush()
