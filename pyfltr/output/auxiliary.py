import json
import pathlib
import sys

OUTPUT_FORMATS: tuple[str, ...] = ("text", "json", "jsonl")
VALID_OUTPUT_FORMATS: frozenset[str] = frozenset(OUTPUT_FORMATS)


class OutputFileError(Exception):
    def __init__(self, output_file: pathlib.Path, error: OSError) -> None:
        blocking = next((parent for parent in output_file.parents if parent.exists() and not parent.is_dir()), None)
        cause = f"{blocking}はディレクトリではありません" if blocking is not None else error.strerror or str(error)
        super().__init__(
            f"結果を保存できません: {output_file}（{cause}）。`--output-file`には、書き込めるファイルのパスを指定してください。"
        )


def print_json(
    payload: object,
    output_file: pathlib.Path | None = None,
    *,
    indent: int | None = None,
    compact: bool = False,
) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=indent, separators=(",", ":") if compact else None)
    if output_file is not None:
        try:
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_text(text + "\n", encoding="utf-8")
        except OSError as error:
            raise OutputFileError(output_file, error) from error
    else:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
