import errno
import os
import shutil
import typing


def get_env_path(env: typing.Mapping[str, str]) -> str | None:
    if os.name == "nt":
        for key, value in env.items():
            if key.upper() == "PATH":
                return value
        return None
    return env.get("PATH")


def find_executable(name: str, env: typing.Mapping[str, str] | None = None) -> str | None:
    """実行ファイルをPATHから探す。区切りを含む名前は、指定されたパスとして扱う。 pyfltr: allow-comment

    Windowsの探索はPATHより先に起動ディレクトリを見るため、検査対象に置かれた同名のファイルを選ばないようにする。
    """
    path = None if env is None else get_env_path(env)
    found = shutil.which(name) if path is None else shutil.which(name, path=path)
    if os.name != "nt" or found is None or os.path.dirname(name) or os.path.dirname(found) != os.curdir:
        return found
    entries = (os.environ.get("PATH", "") if path is None else path).split(os.pathsep)
    candidates = (shutil.which(os.path.join(entry, name)) for entry in entries if entry)
    return next((candidate for candidate in candidates if candidate is not None), None)


def launch_arguments(commandline: typing.Sequence[str], env: typing.Mapping[str, str] | None = None) -> list[str] | str:
    """`subprocess`へ渡す引数を返す。外部コマンドは全てこの関数を通して起動する。 pyfltr: allow-comment"""
    name, *arguments = commandline
    found = find_executable(name, env)
    if os.name == "nt":
        # 名前のままCreateProcessへ渡すと、起動ディレクトリの実行ファイルが選ばれる。 pyfltr: allow-comment
        if found is None and not os.path.dirname(name):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)
        if found is not None and is_batch_file(found):
            return batch_command_line(os.path.abspath(found), arguments)
    return [found or name, *arguments]


def is_batch_file(path: str) -> bool:
    return path.lower().endswith((".cmd", ".bat"))


def command_processor() -> str:
    return os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "cmd.exe")


def batch_command_line(script: str, arguments: typing.Sequence[str]) -> str:
    """引数の記号をcmd.exeに解釈させずにバッチファイルを起動するコマンドラインを返す。 pyfltr: allow-comment

    `subprocess`は空白を含む引数だけを引用符で囲むため、`&`や`%`を含む名前がコマンドや変数として扱われる。
    変換の規則はRustの標準ライブラリ（`library/std/src/sys/args/windows.rs`）に合わせる。
    """
    command = " ".join([_quote_batch_argument(script, force=True), *map(_quote_batch_argument, arguments)])
    return f'"{command_processor()}" /e:ON /v:OFF /d /c "{command}"'


def _quote_batch_argument(argument: str, *, force: bool = False) -> str:
    quote = force or not argument or argument.endswith("\\") or any(not _is_plain(char) for char in argument)
    result: list[str] = []
    backslashes = 0
    for char in argument:
        if char == '"':
            result.append("\\" * backslashes + '"')
        elif char == "%":
            # 引用符の中でも変数は展開されるため、空文字列になる展開を足して`%`の対を崩す。 pyfltr: allow-comment
            result.append("%%cd:~,")
        backslashes = backslashes + 1 if char == "\\" else 0
        result.append(char)
    text = "".join(result)
    return f'"{text}{"\\" * backslashes}"' if quote else text


def _is_plain(char: str) -> bool:
    return char.isalnum() or char in "#$*+-./:?@\\_"
