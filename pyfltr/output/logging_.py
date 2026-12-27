import errno
import logging
import os
import pathlib
import stat
import sys
import threading
import typing

import pyfltr.output.auxiliary

text_logger = logging.getLogger("pyfltr.textout")
text_logger.propagate = False

text_output_lock = threading.Lock()

structured_logger = logging.getLogger("pyfltr.structured")
structured_logger.propagate = False


def configure_text_output(stream: typing.TextIO, *, level: int = logging.INFO) -> None:
    for existing in list(text_logger.handlers):
        text_logger.removeHandler(existing)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    text_logger.addHandler(handler)
    text_logger.setLevel(level)


class OutputPipeClosed(BrokenPipeError):
    def __init__(self, stream: typing.TextIO) -> None:
        super().__init__()
        self.stream = stream


class _PipeHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        error = sys.exception()
        if isinstance(error, BrokenPipeError) or (
            sys.platform == "win32"
            and isinstance(error, OSError)
            and error.errno == errno.EINVAL
            and stat.S_ISFIFO(os.fstat(self.stream.fileno()).st_mode)
        ):
            raise OutputPipeClosed(self.stream)
        super().handleError(record)


class _StructuredFileHandler(logging.FileHandler):
    error: pyfltr.output.auxiliary.OutputFileError | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if self.error is None:
            super().emit(record)

    def handleError(self, record: logging.LogRecord) -> None:
        error = sys.exception()
        if isinstance(error, OSError):
            self.error = pyfltr.output.auxiliary.OutputFileError(pathlib.Path(self.baseFilename), error)
        else:
            super().handleError(record)


class _PipeFileHandler(_PipeHandler, _StructuredFileHandler):
    pass


def output_file_failed() -> bool:
    return any(isinstance(h, _StructuredFileHandler) and h.error is not None for h in structured_logger.handlers)


def check_output_file() -> None:
    if output_file_failed() and (error := finish_output_file()) is not None:
        raise error


def finish_output_file() -> pyfltr.output.auxiliary.OutputFileError | None:
    for handler in structured_logger.handlers:
        if isinstance(handler, _StructuredFileHandler):
            structured_logger.removeHandler(handler)
            try:
                handler.close()
            except OSError as error:
                return handler.error or pyfltr.output.auxiliary.OutputFileError(pathlib.Path(handler.baseFilename), error)
            return handler.error
    return None


def configure_structured_output(destination: typing.TextIO | pathlib.Path | None, *, stop_on_broken_pipe: bool = False) -> None:
    for existing in list(structured_logger.handlers):
        structured_logger.removeHandler(existing)
        if isinstance(existing, logging.FileHandler):
            existing.close()
    if destination is None:
        structured_logger.setLevel(logging.INFO)
        return
    handler: logging.Handler
    if isinstance(destination, pathlib.Path):
        destination.parent.mkdir(parents=True, exist_ok=True)
        file_handler = _PipeFileHandler if stop_on_broken_pipe else _StructuredFileHandler
        handler = file_handler(destination, mode="w", encoding="utf-8")
    elif stop_on_broken_pipe:
        handler = _PipeHandler(destination)
    else:
        handler = logging.StreamHandler(destination)
    handler.setFormatter(logging.Formatter("%(message)s"))
    structured_logger.addHandler(handler)
    structured_logger.setLevel(logging.INFO)
