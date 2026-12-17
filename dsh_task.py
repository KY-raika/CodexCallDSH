"""给官方 DSH CLI 加项目内的任务名、交接记录和只查不问的历史检索。Python 3.10+。"""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from dsh_store import CONFIG_FILE, configure, settings, history_dir, writer, require, save

CONFIG = settings()
CWD = Path.cwd().resolve()
HOME = history_dir(CONFIG)
KEY = hashlib.sha256(os.path.normcase(str(CWD)).encode()).hexdigest()[:20]
ROOT = HOME / "codex-tasks" / KEY
MODEL = "deepseek-flash"
EFFORT = "max"


def run_patch():
    """JSON is valid YAML. Override the active selection on start AND resume."""
    route = {"provider": "deepseek-official", "model": MODEL, "reasoningEffort": EFFORT}
    adapter = {"thinking": "enabled", "reasoningEffort": EFFORT}
    rows = [
        {"id": "session-log-deepseek", "config": {"enabled": False}},
        {"id": "agent-default-model", "config": route},
        {"id": "llm-deepseek", "config": adapter},
    ]
    if CONFIG.get("auth") == "desktop":
        cred = Path.home() / ".dsh" / ".credentials.yaml"
        require(cred.is_file(), "本机 DSH 凭据文件不可用。")
        require(not os.environ.get("DEEPSEEK_BASE_URL"), "桌面凭据模式只允许默认官方地址。")
        adapter.update(baseURL="https://api.deepseek.com/anthropic", apiKeyEnv="DEEPSEEK_API_KEY")
        rows.append({"id": "credentials", "disabled": False, "config": {"path": str(cred)}})
    return json.dumps(rows, ensure_ascii=False)


SAFE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,159}")
ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")


def command():
    """支持指定绝对路径、独立 npm 目录、PATH 中的官方命令。"""
    override = os.environ.get("CODEX_DSH_BIN") or CONFIG.get("cli")
    if override:
        exe = Path(override)
        require(exe.is_absolute() and exe.is_file(), "CODEX_DSH_BIN 应是可执行文件的绝对路径。")
        if os.name == "nt" and exe.name.lower() == "dsh.cmd":
            # Resolve the npm entry without letting cmd search the project for node.exe.
            entry = exe.parent / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
            node = shutil.which("node.exe")
            if entry.is_file() and node and not Path(node).resolve().is_relative_to(CWD):
                return [node, str(entry)]
        return [str(exe)]
    prefix = Path(os.environ.get("CODEX_DSH_PREFIX") or Path.home() / ".local" / "codex-dsh-cli")
    require(prefix.is_absolute(), "CODEX_DSH_PREFIX 需要绝对路径。")
    modules = prefix / "node_modules"
    node = modules / "node-win-x64" / "bin" / "node.exe"
    package = modules / "@deepseek-ai" / "dsh"
    if os.name == "nt" and node.is_file() and (package / "package.json").is_file():
        spec = json.loads((package / "package.json").read_text(encoding="utf-8"))["bin"]
        entry = package / (spec if isinstance(spec, str) else spec["dsh"])
        require(entry.is_file(), "独立安装目录中的 dsh 入口缺失。")
        return [str(node), str(entry)]
    require(not os.environ.get("CODEX_DSH_PREFIX"), "独立 npm 环境不完整。")
    found = shutil.which("dsh")
    require(found, "找不到 dsh。请按指南准备运行时，或设置 CODEX_DSH_BIN。")
    exe = Path(found).resolve()
    require(not exe.is_relative_to(CWD), "拒绝自动执行项目内同名程序。请先核对来源，再明确指定路径。")
    return [str(exe)]


def launch(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None):
    cmd = command()
    env = dict(os.environ, DSH_HOME=str(HOME))
    if len(cmd) == 2:
        env["PATH"] = str(Path(cmd[0]).parent) + os.pathsep + env.get("PATH", "")
    return subprocess.Popen(cmd + argv, cwd=CWD, env=env, stdin=stdin,
                            stdout=stdout, stderr=stderr, shell=False)


def same_dir(path):
    return bool(path) and Path(path).is_absolute() and Path(path).resolve() == CWD


def safe_id(s):
    # Windows .cmd 的参数必须来自无 shell 元字符的集合。其他原生 ID 不做改写。
    require(isinstance(s, str) and SAFE_ID.fullmatch(s), "ID 缺失或格式不适合本脚本，请人工核对。")
    return s


def input_text():
    require(not sys.stdin.isatty(), "请通过 UTF-8 管道传入内容。")
    text = sys.stdin.buffer.read().decode("utf-8-sig").strip()
    require(text, "输入不能为空。")
    return text


def records(folder):
    return sorted(folder.glob("run-*.json"))


def read(file):
    obj = json.loads(file.read_text(encoding="utf-8"))
    require(same_dir(obj.get("cwd")) and Path(obj["home"]) in [HOME, *map(Path, CONFIG.get("previous_homes", []))], "记录与当前目录或 DSH_HOME 不符。")
    return obj


def previous(files):
    for file in reversed(files):
        obj = read(file)
        if obj.get("sessionId"):
            return safe_id(obj["sessionId"])
    return None


def print_record(file, brief=False):
    item = read(file)
    state = item.get("review", item["status"])
    title = f"{file.parent.name[5:]}  {item['time']}  {state}  {item.get('sessionId') or '无 ID'}"
    if brief:
        preview = item.get("note") or item.get("answer") or item.get("task") or ""
        print(title, " ".join(preview.split())[-120:])
        return
    print(f"\n{title}\n记录 {file}")
    if "exitCode" in item:
        print(f"运行结果  {item['mode']}  exit={item['exitCode']}  reason={item['reason']}")
    for key, label in [("task", "派单"), ("answer", "DSH 回答"), ("note", "Codex 交接")]:
        if item.get(key):
            print(f"\n[{label}]\n{item[key]}")


def discover():
    """按官方 ACP 协议逐页查询本目录的持久根会话，全程不发送 prompt。"""
    p = launch(["acp"])
    replies = queue.Queue()

    def collect():
        try:
            for line in p.stdout:
                replies.put(line)
        finally:
            replies.put(None)

    threading.Thread(target=collect, daemon=True).start()

    def rpc(i, method, params):
        req = dict(jsonrpc="2.0", id=i, method=method, params=params)
        p.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode())
        p.stdin.flush()
        while True:
            try:
                line = replies.get(timeout=45)
            except queue.Empty:
                raise ValueError("ACP 查询超时。") from None
            require(line, "ACP 已关闭，未收到完整响应。")
            data = json.loads(line)
            if data.get("id") == i:
                require("result" in data, f"ACP 返回错误，请检查版本和配置：{data.get('error')}")
                return data["result"]

    try:
        rpc(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        params = {"cwd": str(CWD)}
        seen = set()
        result = []
        while True:
            page = rpc(len(seen) + 2, "session/list", params)
            result.extend(r for r in page["sessions"] if same_dir(r.get("cwd")))
            cursor = page.get("nextCursor")
            if not cursor:
                return result
            require(cursor not in seen, "ACP 返回重复游标。")
            seen.add(cursor)
            params["cursor"] = cursor
    finally:
        with contextlib.suppress(OSError):
            p.stdin.close()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.terminate()
            p.wait()


def run(folder, item, write, quiet):
    file = folder / ("run-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    sid = item.get("sessionId")
    mode = "workspace-write" if write else "read-only"
    item.update(mode=mode, status="执行中或中断", model=MODEL, requestedEffort=EFFORT)
    # 只记录派单和最终答复。原始工具事件由 DSH 自己持久化。
    with tempfile.TemporaryDirectory(prefix="dsh-task-") as tmp:
        patch = Path(tmp) / "dispatch.yml"
        patch.write_text(run_patch(), encoding="utf-8")
        args = ["headless", "--patch", str(patch), "--json",
                "--permission-mode", mode, "--approval-policy", "never"]
        if sid:
            args.extend(["--session-id", safe_id(sid)])
        args.append("-")
        opened = False
        final = None
        error = False
        with tempfile.TemporaryFile() as prompt, tempfile.TemporaryFile() as errors:
            prompt.write((item["task"] + "\n").encode("utf-8"))
            prompt.seek(0)
            with launch(args, prompt, stderr=errors if quiet else None) as p:
                try:
                    for line in p.stdout:
                        event = json.loads(line)
                        kind = event["type"]
                        require(final is None, "final 之后出现了意外事件。")
                        if kind == "session":
                            actual = safe_id(event.get("sessionId"))
                            require(not opened and (not sid or sid == actual), "会话标识不一致。")
                            require(same_dir(event.get("cwd")), "DSH 工作目录不符。")
                            item["sessionId"] = actual
                            opened = True
                            save(file, item)
                            if not quiet:
                                print(f"DSH  {actual}  {mode}", flush=True)
                        elif kind == "error":
                            error = True
                        elif kind == "final":
                            require(opened and item["sessionId"] == event.get("sessionId"), "最终会话不符。")
                            final = event
                    code = p.wait()
                    if quiet and (code != 0 or error or final is None):
                        errors.seek(0)
                        details = errors.read(4096).decode("utf-8", "replace")
                        if details:
                            print(details, file=sys.stderr)
                except BaseException:
                    if p.poll() is None:
                        p.terminate()
                    raise
    reason = ((final or {}).get("reason") or {}).get("kind")
    ok = opened and code == 0 and not error and reason == "completed" and bool(final.get("text", "").strip())
    item.update(status="待验收" if ok else "失败或未完成", exitCode=code,
                reason=reason, answer=(final or {}).get("text", ""))
    save(file, item)
    if quiet:
        print(f"{item['status']}  {file}")
    else:
        print_record(file)
    require(ok, f"该轮未通过完成检查（退出码 {code}，原因 {reason}）。请先核对实际产物与历史。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    setup = sub.add_parser("configure", help="设置 CLI、认证方式或自动迁移到新的历史目录")
    setup.add_argument("--history-dir", help="新的空目录（绝对路径）")
    setup.add_argument("--cli", help="DSH 可执行文件绝对路径")
    setup.add_argument("--auth", choices=["env", "desktop"], help="使用环境/专用 .env 或官方桌面 API 密钥库")
    sub.add_parser("status", help="显示本机路径和请求配置，不读取密钥")
    sub.add_parser("web", help="在当前历史目录启动仅本机可用的 DSH Web，供用户手动查看")
    sub.add_parser("list", help="仅列当前项目的本地任务")
    sub.add_parser("discover", help="用 DSH ACP 查当前目录的原生会话 ID")
    for key, desc in [("start", "新建，任务从 stdin 读取"), ("resume", "续接，任务从 stdin 读取"),
                      ("show", "查看最近一次交接"), ("history", "查看本地派单与回答"),
                      ("note", "为最近一次调用追加本地交接摘要，内容从 stdin 读取"),
                      ("bind", "把已核实的原生会话登记到新任务名下")]:
        cmd = sub.add_parser(key, help=desc)
        cmd.add_argument("name", help="小写字母、数字、短横线或下划线")
        if key in ("start", "resume"):
            cmd.add_argument("--quiet", action="store_true", help="只输出状态和记录文件，不打印任务与回答")
            cmd.add_argument("--write", action="store_true", help="本轮明确允许工作区写入")
        if key == "resume":
            cmd.add_argument("--retry", action="store_true", help="用户明确要求重试已由 Codex 接管的任务")
        if key == "bind":
            cmd.add_argument("session_id")
        if key == "history":
            cmd.add_argument("--last", type=int, help="只看最后 N 条")
        if key == "note":
            cmd.add_argument("--status", choices=["paused", "done", "blocked", "takeover"],
                             help="手动标记暂停、验收通过、受阻或 Codex 接管，不改变 DSH 的原始退出结果")
    a = parser.parse_args()
    if a.op == "configure":
        configure(a)
        return
    if CONFIG.get("history_dir") and not HOME.is_dir():
        raise ValueError(f"历史目录不可用，请先检查磁盘和路径 {HOME}")
    if not getattr(a, "quiet", False):
        print(f"项目 {CWD}\nDSH_HOME {HOME}\n本地记录 {ROOT}", flush=True)
    if a.op == "status":
        print(f"配置 {CONFIG_FILE}\n模型 {MODEL}  请求强度 {EFFORT}  凭据方式 {CONFIG.get('auth', 'env')}")
        cmd = command()
        print("CLI", *cmd, flush=True)
        with launch(["--version"], stdin=subprocess.DEVNULL, stdout=None) as p:
            require(p.wait() == 0, "DSH CLI 版本检查失败。")
        return
    if a.op == "web":
        with writer("web", CONFIG), launch(["web", "--host", "127.0.0.1", "--port", "0"],
                                           stdin=None, stdout=None) as p:
            require(p.wait() == 0, "DSH Web 已停止。")
        return
    if a.op == "list":
        found = False
        for folder in sorted(ROOT.glob("task-*")):
            files = records(folder)
            if files:
                found = True
                print_record(files[-1], True)
        if not found:
            print("本目录没有本地任务记录。查原生会话可用 discover。")
        return
    if a.op == "discover":
        with writer(KEY, CONFIG):
            print(json.dumps(discover(), ensure_ascii=False, indent=2))
        return
    require(ALIAS.fullmatch(a.name), "任务名须用小写字母或数字开头，限 63 位。")
    folder = ROOT / ("task-" + a.name)
    if a.op in ("show", "history"):
        files = records(folder)
        require(files, "找不到该任务的本地记录。")
        n = 1 if a.op == "show" else a.last
        require(n is None or n > 0, "--last 必须为正数。")
        for file in files[-n:] if n else files:
            print_record(file)
        return
    text = input_text() if a.op != "bind" else ""
    with writer(KEY, CONFIG):
        files = records(folder)
        sid = previous(files)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        if a.op == "note":
            require(files, "任务不存在。")
            item = read(files[-1])
            item["note"] = (item.get("note", "") + f"\n{now}  {text}").strip()
            if a.status:
                item["review"] = {"paused": "已暂停", "done": "已验收", "blocked": "受阻", "takeover": "Codex 已接管"}[a.status]
                if a.status == "takeover":
                    item["takeover"] = True
            save(files[-1], item)
            print_record(files[-1], True)
            return
        if a.op == "resume":
            require(sid, "找不到已保存的 ID。先检查目录、DSH_HOME 和 discover，禁止自动新建。")
            require(not read(files[-1]).get("takeover") or a.retry,
                    "此任务已由 Codex 接管。只有用户明确要求再次交给 DSH 时才使用 --retry。")
        else:
            require(not files, "任务名已使用。请先 show，再选择 resume 或另取名字。")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        item = dict(cwd=str(CWD), home=str(HOME), time=now, sessionId=sid, task=text)
        if a.op == "bind":
            sid = safe_id(a.session_id)
            require(any(r.get("sessionId") == sid for r in discover()), "本目录的 ACP 列表中没有这个 ID。")
            for old in ROOT.glob("task-*"):
                require(previous(records(old)) != sid, f"该 ID 已登记为 {old.name[5:]}。")
            item.update(sessionId=sid, status="已关联，旧内容请查 DSH")
            save(folder / "run-0000.json", item)
            print(f"已关联 {a.name}  {sid}")
        else:
            run(folder, item, a.write, a.quiet)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"dsh_task 出错：{exc}", file=sys.stderr)
        sys.exit(1)
