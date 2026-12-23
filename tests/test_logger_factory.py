"""The log files of a logger stay below a known size."""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from mephew_python_commons import LoggerFactory

BACKUP_COUNT = 3
MAX_BYTES = 2000
#: A file is closed after the message that reaches the limit.
ONE_MESSAGE = 200


GetLogger = Callable[[str], logging.Logger]


@pytest.fixture
def get_logger(tmp_path: Path) -> Iterator[GetLogger]:
    factory = LoggerFactory(log_files_prefix=str(tmp_path / "app"), backup_count=BACKUP_COUNT, max_bytes=MAX_BYTES)
    loggers: list[logging.Logger] = []

    def get(name: str) -> logging.Logger:
        # A name of its own for every test. pytest adds handlers to a logger that already exists,
        # and the factory leaves a logger with handlers alone.
        logger = factory.get_logger(f"{tmp_path.name}.{name}", level=logging.INFO)
        assert len(logger.handlers) == 3
        loggers.append(logger)
        return logger

    yield get
    for logger in loggers:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def _files(directory: Path, name: str) -> list[Path]:
    """The current file and the older ones, without the lock files."""
    return [directory / name, *directory.glob(f"{name}.*")]


def _messages(files: list[Path]) -> list[int]:
    return sorted(int(line.rsplit(" ", 1)[1]) for file in files for line in file.read_text().splitlines())


def test_only_the_newest_messages_of_a_busy_day_are_kept(get_logger: GetLogger, tmp_path: Path) -> None:
    logger = get_logger("first")

    # Many more files than are kept, all of the same day.
    for number in range(1000):
        logger.error("message %d", number)

    for name in ("app.log", "app.error.log"):
        files = _files(tmp_path, name)
        assert len(files) == BACKUP_COUNT + 1
        assert all(file.stat().st_size <= MAX_BYTES + ONE_MESSAGE for file in files)
        kept = _messages(files)
        assert kept == list(range(kept[0], 1000)), "newer messages were deleted before older ones"


def test_loggers_with_one_file_share_its_limit(get_logger: GetLogger, tmp_path: Path) -> None:
    loggers = [get_logger(name) for name in ("first", "second")]

    def write(logger: logging.Logger, offset: int) -> None:
        for number in range(offset, 1000, 2):
            logger.info("message %d", number)

    threads = [threading.Thread(target=write, args=(logger, offset)) for offset, logger in enumerate(loggers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    files = _files(tmp_path, "app.log")
    assert len(files) == BACKUP_COUNT + 1
    assert sum(file.stat().st_size for file in files) <= (MAX_BYTES + ONE_MESSAGE) * (BACKUP_COUNT + 1)
    # Each logger keeps its own order, so the last message of both is in the files.
    assert {998, 999} <= set(_messages(files))


def test_files_of_earlier_days_go_first_and_others_are_left_alone(get_logger: GetLogger, tmp_path: Path) -> None:
    earlier = [tmp_path / f"app.log.2020-01-0{day}" for day in range(1, 6)]
    for file in earlier:
        file.write_text("old")
    other = tmp_path / "app.log.notes"
    other.write_text("keep")
    logger = get_logger("first")

    for number in range(1000):
        logger.info("message %d", number)

    assert not any(file.exists() for file in earlier)
    assert other.read_text() == "keep"


def test_the_default_limit_is_the_one_in_the_readme() -> None:
    defaults = {name: p.default for name, p in inspect.signature(LoggerFactory).parameters.items()}

    assert 2 * (defaults["backup_count"] + 1) * defaults["max_bytes"] == 160 * 1024 * 1024
