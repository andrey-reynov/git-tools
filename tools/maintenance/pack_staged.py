#!/usr/bin/env python3
"""Package one Git index as a self-contained, reversible offline update."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile

if __package__:
    from . import pack_runtime as runtime
else:
    import pack_runtime as runtime


DIFF = (
    "diff", "--cached", "--raw", "-z", "--no-abbrev", "--find-renames",
    "--no-color", "--no-ext-diff", "--no-textconv", "--no-relative",
    "--ignore-submodules=none", "--ita-invisible-in-index", "--src-prefix=a/", "--dst-prefix=b/",
)
PROTECTED = re.compile(
    rb"(?:^|/)(?:\.env(?:\..*)?|\.envrc|\.ssh|\.aws|\.gnupg|\.netrc|\.npmrc|\.pypirc|"
    rb"\.git-credentials|id_(?:rsa|dsa|ecdsa|ed25519)|(?:secrets?|credentials)(?:\..*)?|"
    rb"[^/]*\.(?:sqlite3?|db)(?:[.-][^/]*)?|[^/]*\.(?:pem|p12|pfx|key|kdbx))(?:/|$)", re.I,
)
SENSITIVE = re.compile(
    rb"SQLite format 3\x00|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    rb"(?:gh[pousr]_|github_pat_|glpat-)[a-zA-Z0-9_-]{20,}|"
    rb"(?im:^[ \t]*(?:export[ \t]+)?(?:\w+_)?(?:password|passwd|secret|token|api_key)"
    rb"[ \t]*=[ \t]*['\"]?[\w+/=.-]{8,}['\"]?[ \t]*\r?$)"
)


def staged_diff():
    # Inspect names before asking Git to encode potentially large binary files.
    raw = runtime.git(*DIFF)
    if not raw:
        raise runtime.PackError("Нет изменений в Staged")
    before, after, counts, changes = runtime.parse_changes(raw.removesuffix(b"\0"))
    for name in before.keys() | after.keys():
        if PROTECTED.search(name) or b".git-tools" in name.lower().split(b"/"):
            raise runtime.PackError(f"Защищённый путь {os.fsdecode(name)!r}. Уберите файл из Staged")
    # Inspect both revisions. A deletion can expose a secret in the reverse patch.
    ids = {oid for _, oid in (*before.values(), *after.values())}
    blobs = runtime.git("cat-file", "--batch", data=b"\n".join(sorted(ids)) + b"\n")
    if b"#!/usr/bin/env bash\n# Git Tools offline update." in blobs:
        raise runtime.PackError("Уберите готовый пакет Git Tools из Staged")
    if SENSITIVE.search(blobs):
        raise runtime.PackError("Обнаружены признаки базы данных, закрытого ключа или секрета")
    payload = runtime.git(*DIFF, "--patch", "--binary", "--full-index", "--unified=3")
    if not payload.startswith(raw + b"\0"):
        raise runtime.PackError("Staged изменился во время упаковки. Повторите команду")
    return payload, counts, changes


def render(payload):
    packed = gzip.compress(payload, mtime=0)
    checksum = hashlib.sha256(packed).hexdigest().encode("ascii")
    code = Path(runtime.__file__).read_bytes()
    return (
        b"#!/usr/bin/env bash\n"
        b"# Git Tools offline update. Run from the repository root with --check first.\n"
        b"exec python3 -I -S - \"$@\" 3<&0 <<'GIT_TOOLS_END'\n"
        + code + b"\nsys.stdin = os.fdopen(3)\nraise SystemExit(install('" + checksum + b"', b'''\n"
        + base64.encodebytes(packed) + b"'''))\nGIT_TOOLS_END\n"
    )


def package_name(name):
    if not name or Path(name).name != name or name in (".", "..") or not name.isprintable():
        raise runtime.PackError("Укажите имя файла без пути")
    return name if name.endswith(".sh") else name + ".sh"


def choose_output(output, script, counts, changes):
    while True:
        print("\nPACK\n")
        print(*runtime.project_info(), sep="\n")
        print(f"Файл         {runtime.display(output)}")
        print(f"Размер       {len(script)} байт")
        print("Состояние    Замена пакета\n" if output.exists() else "Состояние    Новый файл\n")
        runtime.show_files(changes)
        runtime.summary(counts)
        choice = input("\n1   Создать обновление\n2   Изменить имя\n3   Изменить директорию\n0   Назад\n> ").strip()
        if choice == "1":
            return output
        if choice == "2":
            name = input("Имя файла > ").strip()
            if name:
                output = output.with_name(package_name(name))
        elif choice == "3":
            path = input("Директория > ").strip()
            if path:
                output = Path(path).expanduser().absolute() / output.name
        elif choice in ("0", "q"):
            return None


def exclude_packages():
    path = Path(os.fsdecode(runtime.git("rev-parse", "--git-path", "info/exclude").rstrip(b"\n")))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise runtime.PackError("info/exclude является ссылкой")
    with path.open("a+b") as stream:
        stream.seek(0)
        rules = stream.read()
        if b"/.git-tools/" not in rules.splitlines():
            if rules and not rules.endswith(b"\n"):
                stream.write(b"\n")
            stream.write(b"/.git-tools/\n")


def save_package(root, output, script):
    folder = root / ".git-tools"
    if output.parent == folder and folder.is_symlink():
        raise runtime.PackError("Каталог .git-tools является ссылкой")
    if output.is_symlink():
        raise runtime.PackError("Выходной файл является ссылкой")
    output = output.resolve()
    if output.is_relative_to(root):
        relative = output.relative_to(root)
        if ".git" in relative.parts or runtime.git("ls-files", "-z", "--", ":(literal)" + str(relative)):
            raise runtime.PackError("Нельзя заменить файл Git или отслеживаемый файл")
    replace = output.exists()
    if replace:
        if not output.is_file():
            raise runtime.PackError("Укажите путь к файлу")
        with output.open("rb") as current:
            if not current.read(64).startswith(b"#!/usr/bin/env bash\n# Git Tools offline update."):
                raise runtime.PackError("Файл уже существует и не является пакетом Git Tools")
    if output.parent == folder:
        exclude_packages()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / "package"
        path.touch(mode=0o600)
        path.write_bytes(script)
        if replace:
            os.replace(path, output)
        else:
            os.link(path, output)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Собрать изменения Staged в .git-tools/update.sh")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("-o", "--output", type=Path, help="Полный или относительный путь к файлу")
    destination.add_argument("--name", default="update", help="Имя пакета внутри .git-tools")
    parser.add_argument("-i", "--interactive", action="store_true", help="Просмотр и выбор пути")
    args = parser.parse_args(argv)
    origin = Path.cwd()
    try:
        root = runtime.repo_root()
        output = (args.output.expanduser().absolute() if args.output
                  else root / ".git-tools" / package_name(args.name))
        os.chdir(root)
        payload, counts, changes = staged_diff()
        script = render(payload)
        if args.interactive:
            output = choose_output(output, script, counts, changes)
            if output is None:
                return None
            if staged_diff()[0] != payload:
                raise runtime.PackError("Staged изменился после просмотра. Повторите упаковку")
        save_package(root, output, script)
    except (KeyboardInterrupt, EOFError):
        print("\nВыход")
        return 130
    except (OSError, runtime.PackError) as exc:
        print(f"Упаковка остановлена. {exc}", file=sys.stderr)
        return 1
    finally:
        os.chdir(origin)
    print("PACK\n")
    runtime.summary(counts)
    print(f"\n{runtime.display(output)}    {len(script)} байт")
    return 0


if __name__ == "__main__":
    sys.exit(main())
