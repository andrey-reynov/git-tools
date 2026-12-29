"""Shared parser and receiver. This file is embedded verbatim in update.sh."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import gzip
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys


class PackError(RuntimeError):
    """Stop without printing the contents of the patch."""


def git(*args, data=None):
    process = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
        input=data, capture_output=True,
        env={**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"},
    )
    if process.returncode:
        raise PackError(process.stderr.decode(errors="replace").strip() or "Ошибка Git")
    return process.stdout


def repo_root():
    return Path(os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n")))


def parse_changes(raw):
    """Read Git's NUL-delimited raw diff. Paths are data, never shell commands."""
    before, after, counts = {}, {}, Counter()
    changes = []
    fields = iter(raw.split(b"\0"))
    for header in fields:
        old_mode, new_mode, old_id, new_id, status = header.removeprefix(b":").split()
        kind = status[:1]
        old = next(fields)
        new = next(fields) if kind == b"R" else old
        if kind not in (b"A", b"D", b"M", b"R"):
            raise PackError("Есть конфликт или неподдерживаемая смена типа файла")
        for mode, oid, path, side in ((old_mode, old_id, old, before), (new_mode, new_id, new, after)):
            if mode == b"000000":
                continue
            if mode not in (b"100644", b"100755"):
                raise PackError("Ссылки и подмодули не упаковываются")
            if any(part in (b"", b".", b"..", b".git") for part in path.lower().split(b"/")):
                raise PackError("Недопустимый путь в обновлении")
            side[path] = (mode, oid)
        counts[kind] += 1
        changes.append((kind, old, new))
    return before, after, counts, changes


def summary(counts, reverse=False):
    for kind, title in ((b"A", "Создание файлов"), (b"M", "Изменение файлов"),
                        (b"D", "Удаление файлов"), (b"R", "Переименование файлов")):
        if reverse:
            kind = {b"A": b"D", b"D": b"A"}.get(kind, kind)
        print(f"{title:<25}{counts[kind]}")


def check_index(paths, before):
    """Even a clean-looking file can have different staged contents."""
    staged = set(git("diff", "--cached", "--name-only", "-z", "--no-renames",
                     "--no-ext-diff", "--no-textconv", "--ignore-submodules=none").split(b"\0"))
    tracked = {}
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if entry:
            info, path = entry.split(b"\t", 1)
            if path in paths:
                mode, oid, stage = info.split()
                if stage != b"0":
                    staged.add(path)
                tracked[path] = mode, oid
    return {p for p in paths if p in staged or tracked.get(p) != before.get(p)}


def matches(name, expected):
    path = Path(os.fsdecode(name))
    for parent in reversed(path.parents):
        if parent.is_symlink() or (parent != Path(".") and (parent / ".git").exists()):
            return False
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return expected is None
    if not expected or not stat.S_ISREG(mode):
        return False
    wanted, oid = expected
    return (bool(mode & stat.S_IXUSR) == (wanted == b"100755")
            and git("hash-object", "--no-filters", "--", name).strip() == oid)


def check_files(paths, expected, conflicts):
    # A checkout filter can transform bytes during apply or run a local program.
    attrs = git("check-attr", "-z", "--stdin", "filter", "ident", "working-tree-encoding", "eol",
                data=b"\0".join(paths) + b"\0").split(b"\0")
    for path, key, value in zip(attrs[::3], attrs[1::3], attrs[2::3]):
        if value not in (b"unspecified", b"unset") and (key, value) != (b"eol", b"lf"):
            conflicts.add(path)
    conflicts.update(p for p in paths if not matches(p, expected.get(p)))
    print(f"{'Конфликты':<25}{len(conflicts)}")
    if conflicts:
        for path in sorted(conflicts):
            print(f"  {os.fsdecode(path)!r}", file=sys.stderr)
        raise PackError("Проверьте содержимое файлов, Staged и атрибуты Git для этих путей")


def display(value):
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(value))


def project_info():
    root = repo_root()
    branch = git("branch", "--show-current").decode(errors="replace").strip()
    return (f"Проект       {display(root.name)}",
            f"Ветка        {display(branch) or 'detached HEAD'}",
            f"Директория   {display(root)}")


def show_files(changes):
    for kind, old, new in changes:
        path = display(os.fsdecode(old))
        if old != new:
            path += " -> " + display(os.fsdecode(new))
        print(f"  {kind.decode()}   {path}")
    print()


def verify(target, before, after, patch, reverse):
    os.chdir(target)
    if repo_root() != Path.cwd():
        raise PackError("Укажите корень целевого репозитория")
    print(*project_info(), sep="\n")
    paths = before.keys() | after.keys()
    check_files(paths, after if reverse else before, check_index(paths, before))
    options = ["-c", "core.autocrlf=false", "-c", "core.eol=lf",
               "apply", "--binary", "--whitespace=nowarn"]
    if reverse:
        options.append("--reverse")
    git(*options, "--check", data=patch)
    return options


def update(target, before, after, counts, changes, patch, *, reverse=False, check=False):
    print("UPDATE\n")
    show_files(changes)
    summary(counts, reverse)
    options = verify(target, before, after, patch, reverse)
    if check:
        print("\nПроверка пройдена. Файлы не изменены")
        return
    git(*options, data=patch)
    expected = before if reverse else after
    if not all(matches(p, expected.get(p)) for p in before.keys() | after.keys()):
        raise PackError("После записи содержимое отличается от пакета. Проверьте git status")
    print("\nИзменения отменены" if reverse else "\nОбновление применено. Проверьте git status")


def menu(target, data):
    origin = Path.cwd()
    reverse = False
    while True:
        os.chdir(origin)
        print(f"Назначение   {display(target)}")
        try:
            update(target, *data, reverse=reverse, check=True)
            valid = True
        except (PackError, OSError) as exc:
            print(f"Проверка не пройдена. {exc}")
            valid = False
        action = "Отменить обновление" if reverse else "Применить обновление"
        if valid:
            print(f"\n1   {action}")
        print("2   Изменить целевую директорию\n3   Показать патч")
        print("4   Проверить применение" if reverse else "4   Проверить откат")
        choice = input("0   Выход\n> ").strip()
        if choice in ("0", "q"):
            return
        if choice == "1" and valid:
            update(target, *data, reverse=reverse)
            return
        if choice == "2":
            path = input("Корень репозитория > ").strip()
            if path:
                target = origin / Path(path).expanduser()
        elif choice == "3":
            for line in data[-1].decode(errors="replace").splitlines():
                print(display(line))
            input("Enter для возврата ")
        elif choice == "4":
            reverse = not reverse


def install(checksum, encoded):
    parser = argparse.ArgumentParser(prog="bash update.sh", description="Меню обновления в терминале")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Применить изменения в рабочем каталоге")
    action.add_argument("--reverse", action="store_true", help="Отменить применение до git add")
    parser.add_argument("--check", action="store_true", help="Только проверить, можно вместе с --reverse")
    parser.add_argument("--target", type=Path, default=Path.cwd(), help="Корень целевого репозитория")
    args = parser.parse_args()
    # Do not let inherited Git overrides redirect a chosen working tree.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        os.environ.pop(name, None)
    try:
        packed = base64.b64decode(b"".join(encoded.split()), validate=True)
        if hashlib.sha256(packed).hexdigest() != checksum:
            raise PackError("Контрольная сумма не совпадает. Скопируйте update.sh заново")
        raw, separator, patch = gzip.decompress(packed).partition(b"\0\0")
        if not separator or not patch:
            raise PackError("Пустой пакет")
        data = (*parse_changes(raw), patch)
        target = Path.cwd() / args.target.expanduser()
        if not (args.check or args.apply or args.reverse) and sys.stdin.isatty() and sys.stdout.isatty():
            menu(target, data)
        else:
            update(target, *data, reverse=args.reverse, check=args.check or not (args.apply or args.reverse))
        return 0
    except (KeyboardInterrupt, EOFError):
        print("\nВыход")
        return 130
    except (ValueError, StopIteration):
        print("Повреждён пакет. Скопируйте update.sh заново", file=sys.stderr)
    except (PackError, OSError) as exc:
        print(f"Остановлено. {exc}", file=sys.stderr)
    return 1
