"""Local configuration and verified history moves for CodexCallDSH (stdlib only)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

CONFIG_DIR = Path.home() / ".config" / "codex-call-dsh"
CONFIG_FILE = CONFIG_DIR / "config.json"
HISTORY_TREES = ("sessions", "codex-tasks", "attachments", "storages")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def save(file, obj):
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=file.parent,
                                     suffix=".tmp", delete=False) as out:
        json.dump(obj, out, ensure_ascii=False, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, file)


def absolute(value):
    p = Path(value).expanduser()
    require(p.is_absolute(), "请用绝对路径。")
    return p.resolve()


def settings():
    if not CONFIG_FILE.exists():
        return {}
    data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict) and data.get("version") == 1, "本机配置版本不兼容。")
    return data


def history_dir(cfg):
    return absolute(cfg.get("history_dir") or os.environ.get("DSH_HOME") or Path.home() / ".dsh-codex")


@contextlib.contextmanager
def exclusive(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise ValueError("DSH 正在使用或迁移这份记录，或目录无权加锁。请先核实运行状态。") from e
        yield


@contextlib.contextmanager
def writer(key, cfg):
    # Start briefly under the configuration lock. Long jobs only lock their project.
    with contextlib.ExitStack() as active:
        with exclusive(CONFIG_DIR / "config.lock"):
            require(settings() == cfg, "本机设置刚刚发生变化，请重新执行。")
            if cfg.get("history_dir"):
                require(history_dir(cfg).is_dir(), "历史盘不可用，请恢复连接后再执行。")
            active.enter_context(exclusive(CONFIG_DIR / "locks" / (key + ".lock")))
        yield


def regular(path):
    info = path.lstat()
    require(not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400),
            f"不迁移符号链接或重解析点，请先核对 {path}")
    require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), f"发现非常规文件 {path}")
    return stat.S_ISDIR(info.st_mode)


def snapshot(home):
    """Hash every included file, including compressed native sessions. Never open secrets."""
    result = {}

    def visit(p):
        rel = p.relative_to(home)
        if regular(p):
            result[rel] = None
            for child in p.iterdir():
                visit(child)
        else:
            h = hashlib.sha256()
            with p.open("rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(block)
            result[rel] = h.hexdigest()

    for name in HISTORY_TREES:
        p = home / name
        if os.path.lexists(p):
            require(regular(p), f"历史目录不是文件夹 {p}")
            visit(p)
    return result


def migrate(old, new):
    require(not new.is_relative_to(old) and not old.is_relative_to(new),
            "新旧目录不能相互包含。")
    require(new.parent != new and new != Path.home().resolve(), "请选择独立的历史文件夹。")
    require(not new.is_relative_to(Path(__file__).resolve().parent), "历史目录需要与 Skill 包分开。")
    require(not new.exists() or (new.is_dir() and not any(new.iterdir())),
            "目标目录非空。为避免覆盖，请指定新的空目录。")
    before = snapshot(old)
    new.mkdir(mode=0o700, parents=True, exist_ok=True)
    for rel, digest in before.items():
        target = new / rel
        if digest is None:
            target.mkdir(mode=0o700)
        else:
            with (old / rel).open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if os.name != "nt":
                target.chmod(0o600)
    require(before == snapshot(new) == snapshot(old),
            "复制校验失败或源目录发生变化。当前路径未切换，旧数据仍在。")
    return sum(v is not None for v in before.values())


def configure(args):
    require(args.history_dir or args.cli or args.auth, "请至少指定一项配置。")
    with exclusive(CONFIG_DIR / "config.lock"), contextlib.ExitStack() as locks:
        for file in (CONFIG_DIR / "locks").glob("*.lock"):
            locks.enter_context(exclusive(file))
        cfg = settings()
        old = history_dir(cfg)
        if args.cli:
            exe = absolute(args.cli)
            require(exe.is_file(), "CLI 路径不存在。")
            cfg["cli"] = str(exe)
        if args.auth:
            if args.auth == "desktop":
                require((Path.home() / ".dsh" / ".credentials.yaml").is_file(),
                        "未找到 DSH 桌面凭据文件，请使用 env 模式。")
            cfg["auth"] = args.auth
        new = absolute(args.history_dir) if args.history_dir else old
        if "history_dir" in cfg and not old.is_dir():
            raise ValueError("原历史目录不可用。请挂载原盘后重试，避免误切到空目录。")
        copied = 0
        if old != new:
            copied = migrate(old, new)
            if copied:
                cfg["previous_homes"] = list(dict.fromkeys(cfg.get("previous_homes", []) + [str(old)]))
        else:
            new.mkdir(mode=0o700, parents=True, exist_ok=True)
        cfg.update(version=1, history_dir=str(new))
        save(CONFIG_FILE, cfg)
        print(f"当前历史目录 {new}\n已校验并复制 {copied} 个文件。旧目录保留。")
        print(f"本机配置 {CONFIG_FILE}")
