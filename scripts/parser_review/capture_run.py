import json
import os
import pathlib
import typing
import unittest.mock

import pyfltr.cli.main
import pyfltr.command.core_
import pyfltr.state.archive

CAPTURE_ENV = "PARSER_REVIEW_CAPTURE"
EXPECTED_ARGS_ENV = "PARSER_REVIEW_EXPECTED_ARGS"


def main() -> None:
    destination = pathlib.Path(os.environ[CAPTURE_ENV])
    expected_args: list[str] = json.loads(os.environ[EXPECTED_ARGS_ENV])
    captured: list[str] = []
    missing_args: list[str] = expected_args
    commandline_observed = False
    original = pyfltr.command.core_.ExecutionRequest.parse_errors
    write_tool_result = pyfltr.state.archive.ArchiveStore.write_tool_result

    def recording(self: pyfltr.command.core_.ExecutionRequest, output: str, error_pattern: str | None) -> typing.Any:
        captured.append(output)
        return original(self, output, error_pattern)

    def record_result(
        store: pyfltr.state.archive.ArchiveStore, run_id: str, result: pyfltr.command.core_.CommandResult
    ) -> None:
        nonlocal missing_args, commandline_observed
        actual_args = set(result.commandline)
        commandline_observed = bool(actual_args)
        missing_args = [arg for arg in expected_args if arg not in actual_args]
        write_tool_result(store, run_id, result)

    with (
        unittest.mock.patch.object(pyfltr.command.core_.ExecutionRequest, "parse_errors", recording),
        unittest.mock.patch.object(pyfltr.state.archive.ArchiveStore, "write_tool_result", record_result),
    ):
        try:
            pyfltr.cli.main.main()
        finally:
            destination.write_text(
                json.dumps(
                    {"parse_inputs": captured, "commandline_observed": commandline_observed, "missing_args": missing_args},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )


if __name__ == "__main__":
    main()
