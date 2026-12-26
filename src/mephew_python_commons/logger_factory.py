"""A utility module for creating and configuring standard loggers.

This module provides a LoggerFactory class to simplify the process of
setting up a consistent logging structure across an application. It includes
support for console logging and general/error-specific rotated log files.
"""

import logging
import re
import threading
from pathlib import Path

from concurrent_log_handler import ConcurrentTimedRotatingFileHandler

#: 10 MiB. With 7 older files a log takes at most 80 MiB, and a logger with its error log 160 MiB.
DEFAULT_MAX_BYTES = 10 * 1024 * 1024


class _RotatingFileHandler(ConcurrentTimedRotatingFileHandler):
    """Starts a new file at midnight and at a size limit, and deletes the oldest files first.

    The base class orders the files of one day by the number at the end of their names. It also gives
    the name of a deleted file to the next one, which then counts as the oldest and is deleted at once.
    """

    def write_rollover_time(self) -> None:
        """Saves the time of the next daily file for the other loggers, without waiting for the disk.

        The base class syncs the lock file to the disk while it holds the lock of the log. On a busy disk
        that takes seconds, and every thread that logs has to wait. A time that is lost in a power cut is
        simply computed again.
        """
        lock_file = self.clh.stream_lock
        if not lock_file or not self.clh.is_locked:
            return
        lock_file.seek(0)
        lock_file.write(str(self.rolloverAt))
        lock_file.truncate()
        lock_file.flush()

    def getFilesToDelete(self) -> list[str]:
        current = Path(self.baseFilename)
        older_name = re.compile(re.escape(current.name) + r"\.\d{4}-\d{2}-\d{2}(\.\d+)?")
        older_files = [file for file in current.parent.iterdir() if older_name.fullmatch(file.name)]
        # The time of the last message in the file.
        older_files.sort(key=lambda file: file.stat().st_mtime_ns, reverse=True)
        return [str(file) for file in older_files[self.backupCount :]]


class LoggerFactory:
    """A factory for creating and configuring standardized logger instances."""

    # Default formatter for log messages written to files.
    # Format: <LoggerName> <ThreadName>; <YYYY-MM-DD HH:MM:SS>; <LogLevel>; <Message>
    DEFAULT_FILE_LOG_FORMATTER = logging.Formatter(
        "%(name)s %(threadName)s; %(asctime)s; %(levelname)s; %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )

    # Default formatter for log messages written to the console (stream).
    # Format: <LoggerName> <ThreadName>; <HH:MM:SS>; <LogLevel>; <Message>
    DEFAULT_STREAM_LOG_FORMATTER = logging.Formatter(
        "%(name)s %(threadName)s; %(asctime)s; %(levelname)s; %(message)s",
        "%H:%M:%S",
    )

    def __init__(
        self,
        *,
        log_files_prefix: str,
        backup_count: int = 7,
        max_bytes: int = DEFAULT_MAX_BYTES,
        encoding: str = "utf-8",
        file_log_formatter: logging.Formatter = DEFAULT_FILE_LOG_FORMATTER,
        stream_log_formatter: logging.Formatter = DEFAULT_STREAM_LOG_FORMATTER,
    ):
        """Initializes the factory with a common logging configuration.

        This configuration acts as the default for all loggers created by this factory.

        Args:
            log_files_prefix (str): The base prefix for log file names. This will be
                used to generate `{log_files_prefix}.log` and `{log_files_prefix}.error.log`
                by default
            backup_count (int, optional): The number of older files to keep for each log file.
                Defaults to 7. With 0 nothing is ever deleted
            max_bytes (int, optional): The size at which a log file is closed and a new one started,
                besides the daily change at midnight. Defaults to 10 MiB. 0 turns the size limit off
            encoding (str, optional): The encoding for log files
                Defaults to "utf-8"
            file_log_formatter (logging.Formatter, optional): The default formatter
                for file-based logs. Defaults to `DEFAULT_FILE_LOG_FORMATTER`
            stream_log_formatter (logging.Formatter, optional): The default formatter
                for console-based logs. Defaults to `DEFAULT_STREAM_LOG_FORMATTER`
        """
        self._log_files_prefix = log_files_prefix
        self._backup_count = backup_count
        self._max_bytes = max_bytes
        self._encoding = encoding
        self._file_log_formatter = file_log_formatter
        self._stream_log_formatter = stream_log_formatter

        self._lock = threading.Lock()

    def get_logger(
        self,
        name: str,
        *,
        level: int,
        log_file_name: str | None = None,
        error_log_file_name: str | None = None,
        file_log_formatter: logging.Formatter | None = None,
        stream_log_formatter: logging.Formatter | None = None,
    ) -> logging.Logger:
        """Sets up and returns a custom logger, with options to override factory settings.

        If an override argument (e.g., `log_file_name`) is not provided, this method
        will use the default configuration from the factory instance.

        Args:
            name (str): The name of the logger, typically `__name__`
            level (int): The minimum logging level for the logger (e.g., logging.INFO)
            log_file_name (str | None, optional): Overrides the default general log
                file name. If None, uses the factory's default: `{log_files_prefix}.log`
            error_log_file_name (str | None, optional): Overrides the default error log
                file name. If None, uses the factory's default: `{log_files_prefix}.error.log`
            file_log_formatter (logging.Formatter | None, optional): Overrides the
                factory's default file formatter
            stream_log_formatter (logging.Formatter | None, optional): Overrides the
                factory's default stream formatter

        Returns:
            logging.Logger: A configured logger instance.
        """
        with self._lock:
            # Determine the final configuration, using overrides if provided, otherwise factory defaults.
            final_log_file_name = log_file_name or f"{self._log_files_prefix}.log"
            final_error_log_file_name = error_log_file_name or f"{self._log_files_prefix}.error.log"
            final_file_formatter = file_log_formatter or self._file_log_formatter
            final_stream_formatter = stream_log_formatter or self._stream_log_formatter

            logger = logging.getLogger(name)

            if logger.handlers:
                if logger.level > level:
                    logger.setLevel(level)

                # Skip the rest of the configuration if the logger already has handlers to avoid duplicate handlers.
                return logger

            logger.setLevel(level)
            logger.propagate = False

            # Handler for writing ERROR level logs to a separate, rotated file.
            error_log_file_handler = _RotatingFileHandler(
                final_error_log_file_name,
                when="midnight",
                backupCount=self._backup_count,
                maxBytes=self._max_bytes,
                encoding=self._encoding,
            )
            error_log_file_handler.setFormatter(final_file_formatter)
            error_log_file_handler.setLevel(logging.ERROR)

            # Handler for writing all logs to a general, rotated file.
            general_log_file_handler = _RotatingFileHandler(
                final_log_file_name,
                when="midnight",
                backupCount=self._backup_count,
                maxBytes=self._max_bytes,
                encoding=self._encoding,
            )
            general_log_file_handler.setFormatter(final_file_formatter)

            # Handler for writing logs to the console/stream (e.g., stdout).
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(final_stream_formatter)

            logger.addHandler(general_log_file_handler)
            logger.addHandler(error_log_file_handler)
            logger.addHandler(stream_handler)

            return logger
