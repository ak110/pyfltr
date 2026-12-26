import json
import os
import pathlib
import tempfile
import typing


def read_json_object(path: pathlib.Path) -> dict[str, typing.Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"記録がJSONオブジェクトではありません: {path}")
    return data


def write_json_replacing(path: pathlib.Path, data: dict[str, typing.Any], *, indent: int | None = None) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as file:
        temp_path = pathlib.Path(file.name)
        try:
            file.write(text)
        except BaseException:
            file.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
