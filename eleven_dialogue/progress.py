from __future__ import annotations

import os
import sys
import threading
import time

from loguru import logger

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
            logger.warning("Экстренный выход по ESC/q")
            os._exit(130)


class ParallelProgress:
    """Отслеживание прогресса нескольких параллельных задач."""

    def __init__(self, total_tasks: int, use_logger: bool = True):
        self.total_tasks = total_tasks
        self.completed = 0
        self.failed = 0
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._stop_event = threading.Event()
        self.use_logger = use_logger
        self._task_status: dict[int, dict] = {}  # scene_index -> {status, elapsed}

    def start_display(self) -> None:
        """Запускает фоновый поток отображения прогресса."""
        self._stop_event.clear()
        self._display_thread = threading.Thread(target=self._display_loop, daemon=True)
        self._display_thread.start()

    def stop_display(self) -> None:
        """Останавливает отображение прогресса."""
        self._stop_event.set()
        if hasattr(self, '_display_thread'):
            self._display_thread.join(timeout=1)

    def _display_loop(self) -> None:
        """Цикл отображения статуса всех потоков."""
        spinner = "|/-\\"
        index = 0

        while not self._stop_event.is_set():
            with self._lock:
                lines = []
                for task_id, task_info in sorted(self._task_status.items()):
                    status = task_info.get("status", "unknown")
                    elapsed = task_info.get("elapsed", 0)
                    lines.append(f"  [{status}] Сцена {task_id} | {elapsed:.1f} сек")

            if lines:
                status_str = f"{spinner[index % len(spinner)]} Прогресс:\n" + "\n".join(lines)
                # В консоли обновляем одной строкой
                sys.stdout.write(f"\r{status_str}\n")
                sys.stdout.flush()

            index += 1
            time.sleep(0.5)

    def update_task(self, scene_index: int, status: str, elapsed: float = 0) -> None:
        """Обновляет статус задачи."""
        with self._lock:
            self._task_status[scene_index] = {"status": status, "elapsed": elapsed}

    def complete_task(self, scene_index: int, success: bool = True) -> None:
        """Отмечает задачу завершённой."""
        with self._lock:
            if scene_index in self._task_status:
                self._task_status[scene_index]["status"] = "✓" if success else "✗"
            self.completed += 1

    def get_summary(self) -> str:
        """Возвращает итоговый текст прогресса."""
        with self._lock:
            done = self.completed + self.failed
            return f"Завершено: {done}/{self.total_tasks}, успешно: {self.completed}, ошибок: {self.failed}"


def show_waiting_progress(stop_event: threading.Event, label: str, scene_index: int | None = None) -> None:
    """Показ прогресса ожидания (используется в api_client.py)."""
    started_at = time.monotonic()
    progress_manager.register_task(scene_index, label)
    try:
        while not stop_event.is_set():
            check_emergency_exit_key()
            time.sleep(0.1)
    finally:
        elapsed = time.monotonic() - started_at
        progress_manager.unregister_task(scene_index, label, success=True, elapsed=elapsed)


class LineBufferedStreamWrapper:
    def __init__(self, stream, manager):
        self.stream = stream
        self.manager = manager
        self._buffer = []

    def write(self, data):
        if not data:
            return 0
            
        with self.manager.lock:
            if self.manager.is_writing:
                return self.stream.write(data)
            
            self._buffer.append(data)
            if "\n" in data:
                self.flush_buffer()
            return len(data)

    def flush_buffer(self):
        if not self._buffer:
            return
        
        full_data = "".join(self._buffer)
        self._buffer.clear()
        
        self.manager.clear()
        self.manager.is_writing = True
        try:
            self.stream.write(full_data)
            self.stream.flush()
        finally:
            self.manager.is_writing = False
            self.manager.restore()

    def flush(self):
        with self.manager.lock:
            if not self.manager.is_writing:
                self.flush_buffer()
            self.stream.flush()

    def isatty(self):
        return self.stream.isatty()

    def fileno(self):
        return self.stream.fileno()

    @property
    def encoding(self):
        return getattr(self.stream, "encoding", "utf-8")

    @property
    def closed(self):
        return getattr(self.stream, "closed", False)

    @property
    def errors(self):
        return getattr(self.stream, "errors", "strict")

    @property
    def newlines(self):
        return getattr(self.stream, "newlines", None)


class TerminalProgressManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.active_tasks = {}  # scene_index -> {label, started_at}
        self.is_visible = False
        self.last_line_count = 0
        self.is_writing = False
        self.bg_thread = None
        self.stop_event = threading.Event()
        self.spinner_index = 0
        self._stdout_wrapper = None
        self._stderr_wrapper = None
        
        # Check if stdout/stderr are TTYs and try to enable ANSI
        self.enabled = sys.stdout.isatty() and sys.stderr.isatty()
        if self.enabled:
            self.enabled = self._enable_ansi_escape()

    def _enable_ansi_escape(self) -> bool:
        if os.name != 'nt':
            return True
        import ctypes
        try:
            kernel32 = ctypes.windll.kernel32
            hStdOut = kernel32.GetStdHandle(-11) # STD_OUTPUT_HANDLE
            if hStdOut == -1 or hStdOut is None:
                return False
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(hStdOut, ctypes.byref(mode)):
                # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
                if kernel32.SetConsoleMode(hStdOut, mode.value | 0x0004):
                    return True
        except Exception:
            pass
        return False

    def start(self):
        with self.lock:
            if not self.enabled:
                return
            if self._stdout_wrapper is None:
                self._stdout_wrapper = LineBufferedStreamWrapper(sys.stdout, self)
                sys.stdout = self._stdout_wrapper
            if self._stderr_wrapper is None:
                self._stderr_wrapper = LineBufferedStreamWrapper(sys.stderr, self)
                sys.stderr = self._stderr_wrapper
                
            self.stop_event.clear()
            self.bg_thread = threading.Thread(target=self._display_loop, daemon=True)
            self.bg_thread.start()

    def stop(self):
        self.stop_event.set()
        if self.bg_thread:
            self.bg_thread.join(timeout=1)
            self.bg_thread = None
            
        with self.lock:
            self.clear()
            if self._stdout_wrapper is not None:
                sys.stdout = self._stdout_wrapper.stream
                self._stdout_wrapper = None
            if self._stderr_wrapper is not None:
                sys.stderr = self._stderr_wrapper.stream
                self._stderr_wrapper = None

    def register_task(self, scene_index: int | None, label: str):
        if scene_index is None:
            return
        with self.lock:
            self.clear()
            self.active_tasks[scene_index] = {
                "label": label,
                "started_at": time.monotonic()
            }
            self.restore()

    def unregister_task(self, scene_index: int | None, label: str, success: bool, elapsed: float):
        if scene_index is None:
            return
        with self.lock:
            self.clear()
            if scene_index in self.active_tasks:
                del self.active_tasks[scene_index]
            
            # Print the completed task status line nicely
            status_char = "✓" if success else "✗"
            time_part = f"готово за {elapsed:.1f} сек" if success else f"ошибка через {elapsed:.1f} сек"
            print(f"  {status_char} [Сцена {scene_index}] {label} | {time_part}")
            self.restore()

    def clear(self):
        if not self.enabled or not self.is_visible:
            return
        
        self.is_writing = True
        try:
            if self.last_line_count > 0:
                # Clear current line
                sys.stdout.write("\r\033[K")
                # Clear previous lines
                for _ in range(self.last_line_count - 1):
                    sys.stdout.write("\033[A\r\033[K")
                sys.stdout.flush()
        finally:
            self.is_writing = False
            self.is_visible = False

    def restore(self):
        if not self.enabled or self.is_visible or not self.active_tasks:
            return
            
        self.is_writing = True
        try:
            lines = []
            spinner = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
            spinner_char = spinner[self.spinner_index % len(spinner)]
            
            for scene_idx, task_info in sorted(self.active_tasks.items()):
                label = task_info["label"]
                started_at = task_info["started_at"]
                elapsed = time.monotonic() - started_at
                lines.append(f"  {spinner_char} [Сцена {scene_idx}] {label} | ожидание: {elapsed:.1f} сек")
                
            if lines:
                status_str = "\n".join(lines)
                sys.stdout.write(status_str)
                sys.stdout.flush()
                self.last_line_count = len(lines)
                self.is_visible = True
        finally:
            self.is_writing = False

    def _display_loop(self):
        while not self.stop_event.is_set():
            time.sleep(0.1)
            check_emergency_exit_key()
            with self.lock:
                if not self.active_tasks:
                    continue
                self.spinner_index += 1
                self.clear()
                self.restore()


progress_manager = TerminalProgressManager()