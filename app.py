"""Codex Session Picker. Python 3.14+, local read-only source, no third-party packages."""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from compression import zstd

WEB = Path(__file__).resolve().parent / "web"
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
ROLLOUT = re.compile(
    rf"rollout-(\d{{4}})-(\d\d)-(\d\d)T[0-9T:.+-]+-({UUID})(?:_({UUID}))?\.jsonl(?:\.zst)?",
    re.IGNORECASE,
)
CHUNK = 1024 * 1024
MAX_LINE = 16 * CHUNK


class PickerError(Exception):
    """Safe to display to a local user."""


def require(condition, message):
    if not condition:
        raise PickerError(message)


def guid(key):
    return isinstance(key, str) and re.fullmatch(UUID, key, re.IGNORECASE)


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def newest(home, base):
    paths = []
    for file in home.glob(base + "_*.sqlite"):
        version = file.stem.removeprefix(base + "_")
        if version.isdecimal() and not linked(file):
            paths.append((int(version), file))
    return max(paths, default=(0, None))[1]


def linked(p):
    return p.is_symlink() or p.is_junction()


def connect(p):
    db = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def table(db, name, fields):
    # Only read the columns needed for the catalog. Support older schemas.
    allowed = {r[1] for r in db.execute(f'PRAGMA table_info("{name}")')}
    cols = sorted(allowed.intersection(fields.split()))
    if cols:
        for row in db.execute(f'SELECT {",".join(cols)} FROM "{name}"'):
            yield dict(row)


def catalog(home):
    dbfile = newest(home, "state")
    index, groups, roots = {}, {}, []
    if dbfile:
        with closing(connect(dbfile)) as db:
            projects = list(table(db, "projects", "id name position"))
            for p in sorted(projects, key=lambda v: v.get("position") or 0):
                if p.get("id"):
                    groups[p["id"]] = p.get("name") or "未命名项目"
            for root in table(db, "project_roots", "project_id path"):
                if root.get("path") and root.get("project_id") in groups:
                    roots.append((Path(root["path"]), root["project_id"]))
            for row in table(
                db,
                "threads",
                "id project_id name title updated_at created_at model cwd source thread_source rollout_path",
            ):
                if guid(row.get("id")):
                    index[row["id"]] = row
    prefs = read_json(home / ".codex-global-state.json")
    mapping = prefs.get("app-server-project-id-by-legacy-project-id-by-host", {}).get(
        "local:" + str(home), {}
    )
    for key, obj in prefs.get("local-projects", {}).items():
        key = mapping.get(key, key)
        if key in groups or not isinstance(obj, dict):
            continue
        paths = [Path(p) for p in obj.get("rootPaths", []) if isinstance(p, str)]
        match = next((k for path, k in roots if path in paths), None)
        if match:
            mapping[key] = match
            continue
        groups[key] = obj.get("name") or "未命名项目"
        roots.extend((path, key) for path in paths)
    roots.sort(key=lambda pair: -len(pair[0].parts))
    for i, assignment in prefs.get("thread-project-assignments", {}).items():
        if (
            i in index
            and isinstance(assignment, dict)
            and assignment.get("projectKind") == "local"
        ):
            old = assignment.get("projectId")
            if index[i].get("project_id") not in groups:
                index[i]["project_id"] = mapping.get(old, old)
    return index, groups, roots, set(prefs.get("projectless-thread-ids", []))


def local_files(home):
    for name in ("sessions", "archived_sessions"):
        root = home / name
        if linked(root) or not root.is_dir():
            continue
        for d, dirs, names in root.walk():
            dirs[:] = [n for n in dirs if not linked(d / n)]
            for n in names:
                m = ROLLOUT.fullmatch(n)
                if m and not linked(d / n) and (d / n).is_file():
                    yield m, d / n


@contextmanager
def source(row):
    path = row["path"]
    home = row["home"]
    root = home / ("archived_sessions" if row["archive"] else "sessions")
    require(
        not linked(path) and not linked(root) and path.resolve().is_relative_to(root),
        "记录路径已变化，请刷新。",
    )
    with path.open("rb") as stream:
        st = os.fstat(stream.fileno())
        require(stat.S_ISREG(st.st_mode), "不是普通文件")
        if path.suffix == ".zst":
            with zstd.open(stream, "rb") as f:
                yield f
        else:
            yield stream
        after = os.fstat(stream.fileno())
        require(
            (st.st_size, st.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
            "会话写入中，请等本轮结束后重试。",
        )


def header(f, i):
    line = f.readline(MAX_LINE)
    require(line.endswith(b"\n"), "记录头过大或不完整")
    obj = json.loads(line)
    meta = obj.get("payload", {})
    require(obj.get("type") == "session_meta" and meta.get("id") == i, "会话编号不一致")
    return meta, line


def parts(f, i):
    _, last = header(f, i)
    yield last
    while block := f.read(CHUNK):
        yield block
        last = block
    require(last.endswith(b"\n"), "记录末尾不完整，请等写入结束。")


def stamp(value, default):
    try:
        value = float(value or default)
        if value > 1e11:
            value /= 1000
        return dt.datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, TypeError, ValueError, OSError):
        return dt.datetime.fromtimestamp(default).strftime("%Y-%m-%d %H:%M")


def human(record):
    kind = record.get("thread_source")
    src = record.get("source")
    return (
        kind in (None, "user", "agent_forked_thread")
        and not isinstance(src, dict)
        and not str(src).lstrip().startswith(("{", "subagent"))
    )


def scan(home):
    warnings = []
    try:
        index, groups, roots, loose = catalog(home)
    except (sqlite3.Error, AttributeError, TypeError, ValueError):
        index, groups, roots, loose = {}, {}, [], set()
        warnings.append("无法读取索引，已改用本地日志。")
    history = newest(home, "thread_history")
    indexed = set()
    if history:
        try:
            with closing(connect(history)) as db:
                fields = {r[1] for r in db.execute("pragma table_info(thread_items)")}
                if {"thread_id", "item_json", "item_type", "rollout_ordinal"} <= fields:
                    indexed = {
                        r[0]
                        for r in db.execute(
                            "SELECT DISTINCT thread_id FROM thread_items WHERE item_type IN ('userMessage','agentMessage')"
                        )
                    }
        except sqlite3.Error:
            warnings.append("文字索引不可用，将从日志提取问答。")
    candidates = {}
    for m, path in local_files(home):
        i = m[4]
        item = index.get(i, {})
        if not human(item):
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        expected = item.get("rollout_path")
        score = (
            bool(expected and path in (Path(expected), Path(str(expected) + ".zst"))),
            st.st_mtime_ns,
        )
        if i not in candidates or score > candidates[i][0]:
            candidates[i] = (score, path, m, st)
    rows = {}
    skipped = 0
    for i, (_, path, m, st) in candidates.items():
        item = index.get(i, {})
        row = dict(
            id=i,
            path=path,
            home=home,
            history=history if i in indexed else None,
            archive=path.relative_to(home).parts[0] == "archived_sessions",
        )
        try:
            with source(row) as f:
                meta, _ = header(f, i)
            if not human(meta):
                continue
            cwd = Path(item.get("cwd") or meta.get("cwd") or ".")
            key = item.get("project_id")
            if key not in groups:
                key = (
                    None
                    if i in loose
                    else next(
                        (
                            k
                            for p, k in roots
                            if p.is_absolute()
                            and len(p.parts) > 1
                            and cwd.is_relative_to(p)
                        ),
                        None,
                    )
                )
            title = (
                item.get("name")
                or item.get("title")
                or meta.get("title")
                or f"{cwd.name or '对话'} · {i[:8]}"
            )
            parent = meta.get("forked_from_id")
            row.update(
                title=" ".join(str(title).split())[:130] or i,
                folder=cwd.name,
                project=key,
                group=groups.get(key, ""),
                mtime=stamp(item.get("updated_at"), st.st_mtime),
                created=stamp(item.get("created_at"), st.st_mtime)
                if item.get("created_at")
                else "-".join(m.groups()[:3]),
                model=str(item.get("model") or meta.get("model") or "—"),
                bytes=st.st_size,
                valid=True,
                parent=parent if guid(parent) else None,
                split=bool(m[5] or meta.get("history_base")),
                fallback=not row["history"],
            )
            rows[i] = row
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            EOFError,
            zstd.ZstdError,
            PickerError,
        ):
            skipped += 1
    if skipped:
        warnings.append(f"跳过 {skipped} 条无法读取的日志。")
    if not rows:
        warnings.append("未找到本地对话。请检查 CODEX_HOME 或使用 --home 指定目录。")
    return rows, groups, warnings


def from_log(row):
    # Choose one record format per role to avoid repeating mirrored events.
    preferred = set()
    with source(row) as f:
        header(f, row["id"])
        while line := f.readline(MAX_LINE):
            # A tool result or image may be hundreds of megabytes.
            # Drain long lines without materializing them in the Markdown path.
            if not line.endswith(b"\n") and len(line) == MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = f.readline(CHUNK)
                require(line.endswith(b"\n"), "会话仍在写入，请稍后再试。")
                yield "note", "[已跳过一行超过 16 MiB 的内容，详见原始日志]"
                continue
            require(line.endswith(b"\n"), "会话仍在写入，请稍后再试。")
            item = json.loads(line)
            p = item.get("payload") or {}
            kind = p.get("type")
            if item.get("type") == "event_msg" and kind in (
                "user_message",
                "agent_message",
            ):
                role = "user" if kind == "user_message" else "assistant"
                if role in preferred or p.get("phase") == "commentary":
                    continue
                text = p.get("message")
                if isinstance(text, str) and text.strip():
                    preferred.add(role + "-event")
                    yield role, text
            if item.get("type") != "response_item" or kind != "message":
                continue
            role = p.get("role")
            if role not in ("user", "assistant") or p.get("phase") == "commentary":
                continue
            text = "\n".join(
                c["text"]
                for c in p.get("content", [])
                if isinstance(c, dict)
                and c.get("type") in ("input_text", "output_text", "text")
                and isinstance(c.get("text"), str)
            )
            if not text.strip() or text.lstrip().startswith(
                (
                    "<environment_context>",
                    "# AGENTS.md instructions",
                    "<permissions instructions>",
                    "<turn_aborted>",
                )
            ):
                continue
            if role + "-event" not in preferred:
                preferred.add(role)
                yield role, text


def from_db(row):
    with closing(connect(row["history"])) as db:
        sql = """SELECT item_type,item_json FROM thread_items
        WHERE thread_id=? AND item_type IN ('userMessage','agentMessage')
        ORDER BY rollout_ordinal"""
        for kind, raw in db.execute(sql, (row["id"],)):
            item = json.loads(raw)
            if kind == "userMessage":
                yield (
                    "user",
                    "\n".join(
                        c["text"]
                        for c in item.get("content", [])
                        if c.get("type") == "text" and isinstance(c.get("text"), str)
                    ),
                )
            elif item.get("phase") != "commentary":
                yield "assistant", item.get("text") or ""


def messages(row):
    seen = False
    for role, text in from_db(row) if row["history"] else from_log(row):
        if not text.strip():
            continue
        if not seen:
            yield ("# " + row["title"] + "\n\n").encode()
            seen = True
        yield (
            "## "
            + ({"user": "我", "assistant": "Codex", "note": "导出说明"}[role])
            + "\n\n"
            + text
            + "\n\n"
        ).encode()


def allparts(row, raw):
    yield from messages(row)
    if raw:
        with source(row) as f:
            yield from parts(f, row["id"])


patterns = [
    (
        "可能有凭据",
        re.compile(
            rb"(?i)(?:authorization.{0,8}bearer +[a-z0-9._-]{15,}|(?:sk-|ghp_|github_pat_|AKIA|xox[baprs]-)[a-zA-Z0-9_-]{16,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|(?:api[_-]?key|password|access_token)\W{1,9}[a-z0-9_./+=-]{12,})"
        ),
    ),
    (
        "邮箱",
        re.compile(
            rb"(?<![a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]{1,56}@[a-zA-Z0-9.-]{1,65}\.[a-zA-Z]{2,10}\b"
        ),
    ),
    ("内嵌图片", re.compile(rb"data:image/|input_image|image_url.{1,10}data:")),
    (
        "工具输出",
        re.compile(rb"function_call_output|custom_tool_call_output|tool_result"),
    ),
]


def inspect(row, raw):
    found = set()
    tail = b""
    for part in allparts(row, raw):
        data = tail + part
        for label, pat in patterns:
            if label in found:
                continue
            if label == "邮箱":
                start = 0
                while True:
                    at = data.find(b"@", start)
                    if at < 0:
                        break
                    if pat.search(data, max(0, at - 58), at + 83):
                        found.add(label)
                        break
                    start = at + 1
            elif label == "可能有凭据":
                if re.search(
                    rb"(?i)authorization|sk-|ghp_|github_pat_|AKIA|xox[baprs]-|PRIVATE KEY|api[_-]?key|password|access_token",
                    data,
                ) and pat.search(data):
                    found.add(label)
            elif pat.search(data):
                found.add(label)
        tail = data[-512:]
    return [l for l, _ in patterns if l in found]


def package(rows, raw, out, progress):
    out.mkdir(parents=True, exist_ok=True)
    name = (
        ("Codex-Archive-" if raw else "Codex-Text-")
        + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        + ".zip"
    )
    target = out / name
    manifest = []
    with tempfile.TemporaryDirectory(dir=out, prefix=".building-") as folder:
        temp = Path(folder) / "output.zip"
        with zipfile.ZipFile(
            temp,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=2,
            allowZip64=True,
        ) as z:
            for n, row in enumerate(rows):
                progress(n, row)
                i = row["id"]
                entry = {"title": row["title"], "notes": None}
                stream = messages(row)
                first = next(stream, None)
                if first:
                    entry["notes"] = "notes/" + row["created"][:10] + "-" + i + ".md"
                    with z.open(entry["notes"], "w", force_zip64=True) as md:
                        md.write(first)
                        for chunk in stream:
                            md.write(chunk)
                elif not raw:
                    raise PickerError(
                        f"第 {n + 1} 条没有可提取的问答。请取消该条或选择原始日志。"
                    )
                if raw:
                    filename = row["path"].name.removesuffix(".zst")
                    match = ROLLOUT.fullmatch(filename)
                    require(match and match[4] == i, "文件名和会话编号不一致。")
                    rel = (
                        "archived_sessions/"
                        if row["archive"]
                        else "sessions/" + "/".join(match.groups()[:3]) + "/"
                    ) + filename.replace(":", "-")
                    sha = hashlib.sha256()
                    with source(row) as f, z.open(rel, "w", force_zip64=True) as dest:
                        for chunk in parts(f, i):
                            sha.update(chunk)
                            dest.write(chunk)
                    entry.update(
                        id=i,
                        file=rel,
                        project=row["group"] or None,
                        sha256=sha.hexdigest(),
                        segmented=row["split"],
                        branch=bool(row["parent"]),
                    )
                manifest.append(entry)
            z.writestr(
                "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
            )
            if raw:
                z.writestr(
                    "README.txt",
                    (
                        "原始日志含潜在敏感信息。不要发布此 ZIP。\n"
                        "notes 为文字备份，缺少可提取问答时为空。sessions 与 archived_sessions 保留相对结构。\n"
                        "如需尝试续聊，请先备份目标目录并关闭客户端，按会话 ID 排重。不要覆盖同名或同 ID 文件。\n"
                        "仅包含选中的日志。分段与分支记录可能缺失上下文。未复制项目文件、登录配置或索引数据库。\n"
                        "跨系统路径、索引重建和在其他客户端恢复会话均不保证。"
                    ).encode("utf-8-sig"),
                )
        with zipfile.ZipFile(temp) as z:
            require(z.testzip() is None, "压缩包校验失败。")
        require(not target.exists(), "同名文件已存在。")
        temp.rename(target)
    return target


class Picker:
    def __init__(self, home, out, state):
        self.home = home.resolve()
        self.out = out.resolve()
        self.state = state.resolve() / (
            "selection-"
            + hashlib.sha256(str(self.home).encode()).hexdigest()[:16]
            + ".json"
        )
        self.rows = {}
        self.last = None

    def handle(self, request, emit):
        op = request.get("op")
        if op == "load":
            rows, projects, warnings = scan(self.home)
            self.rows = rows
            saved = read_json(self.state).get("selected", [])
            public = [
                {k: v for k, v in r.items() if k not in ("path", "home", "history")}
                for r in rows.values()
            ]
            emit(
                kind="load",
                rows=public,
                projects=[dict(key=k, name=v) for k, v in projects.items()],
                saved=[i for i in saved if guid(i) and i in rows],
                warnings=warnings,
            )
            return
        if op == "show":
            require(self.last and self.last.is_file(), "请先导出。")
            if os.name == "nt":
                os.startfile(str(self.out))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(self.last)])
            else:
                subprocess.Popen(["xdg-open", str(self.out)])
            emit(kind="shown")
            return
        ids = request.get("ids")
        require(
            isinstance(ids, list)
            and all(guid(i) and i in self.rows for i in ids)
            and len(set(ids)) == len(ids),
            "选择无效，请刷新后重试。",
        )
        if op == "save":
            self.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", dir=self.state.parent, delete=False
            ) as f:
                json.dump({"selected": ids}, f)
            os.replace(f.name, self.state)
            emit(kind="save")
            return
        require(ids, "请选择会话。")
        rows = [self.rows[i] for i in ids]
        raw = request.get("raw") is True

        def progress(n, row):
            emit(kind="progress", id=row["id"], index=n + 1, total=len(rows))

        if op == "scan":
            for n, row in enumerate(rows):
                progress(n, row)
                emit(kind="flags", id=row["id"], flags=inspect(row, raw))
            emit(kind="scanned")
        elif op == "export" and request.get("confirmed") is True:
            self.last = package(rows, raw, self.out, progress)
            emit(kind="exported", name=str(self.last))
        else:
            raise PickerError("操作未确认。")


class LocalServer(ThreadingHTTPServer):
    """Loopback UI. The launcher passes a fresh capability in the URL fragment."""

    daemon_threads = False

    def __init__(self, picker):
        super().__init__(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.key = secrets.token_urlsafe(32)
        self.picker = picker
        self.lock = threading.Lock()
        self.active = time.monotonic()


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        pass

    def reply(self, mime, code=200):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()

    def do_GET(self):
        assets = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if (
            self.path not in assets
            or "http://" + self.headers.get("Host", "") != self.server.origin
        ):
            return self.reply("text/plain", 404)
        file, mime = assets[self.path]
        self.reply(mime)
        self.wfile.write((WEB / file).read_bytes())

    def do_POST(self):
        srv = self.server
        if (
            self.path != "/api"
            or "http://" + self.headers.get("Host", "") != srv.origin
            or self.headers.get("Origin") != srv.origin
            or not secrets.compare_digest(
                self.headers.get("X-Picker", "").encode(), srv.key.encode()
            )
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply("text/plain", 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4 * CHUNK:
                raise ValueError
            req = json.loads(self.rfile.read(length))
            if not isinstance(req, dict):
                raise ValueError
        except ValueError:
            return self.reply("text/plain", 400)
        self.reply("application/x-ndjson")

        def emit(**payload):
            self.wfile.write((json.dumps(payload) + "\n").encode())
            self.wfile.flush()

        srv.active = time.monotonic()
        if req.get("op") == "ping":
            return emit(kind="pong")
        with srv.lock:
            try:
                srv.picker.handle(req, emit)
            except PickerError as error:
                emit(kind="error", message=str(error))
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as error:
                emit(
                    kind="error",
                    message="处理失败，请检查日志、目录权限及剩余空间。("
                    + type(error).__name__
                    + ")",
                )
            finally:
                srv.active = time.monotonic()


def demo(root):
    home = root / "demo"
    for j in range(1, 5):
        i = f"00000000-0000-4000-8000-{j:012d}"
        d = home / ("archived_sessions" if j == 4 else "sessions")
        d.mkdir(parents=True, exist_ok=True)
        data = [
            (
                "session_meta",
                dict(
                    id=i,
                    cwd="Studio",
                    title=[
                        "整理旅行清单",
                        "设计天气小组件",
                        "讨论读书计划",
                        "归档示例",
                    ][j - 1],
                ),
            ),
            ("event_msg", dict(type="user_message", message="请给我一个简单的示例。")),
            (
                "event_msg",
                dict(type="agent_message", message="这段文字只用于离线演示。"),
            ),
        ]
        p = d / f"rollout-2026-01-0{j}T10-00-00-{i}.jsonl"
        p.write_text(
            "".join(json.dumps(dict(type=t, payload=b)) + "\n" for t, b in data),
            encoding="utf-8",
        )
    with closing(sqlite3.connect(home / "state_1.sqlite")) as db:
        db.executescript("""
        CREATE TABLE projects(id,name,position);
        INSERT INTO projects VALUES ('design','界面设计',0),('ideas','灵感笔记',1);
        CREATE TABLE threads(id,project_id,model);
        """)
        for j, key in [(1, "ideas"), (2, "design"), (4, "ideas")]:
            db.execute(
                "INSERT INTO threads VALUES (?,?,?)",
                (f"00000000-0000-4000-8000-{j:012d}", key, "Demo"),
            )
        db.commit()
    return home


def main():
    parser = argparse.ArgumentParser(description="Codex Session Picker")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
    )
    parser.add_argument(
        "--out", type=Path, default=Path.home() / "Downloads" / "Codex-Exports"
    )
    parser.add_argument(
        "--demo", action="store_true", help="Use temporary sample sessions only"
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if sys.platform == "darwin":
        state = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        state = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    with tempfile.TemporaryDirectory(prefix="codex-picker-") as temp:
        picker = Picker(
            demo(Path(temp)) if args.demo else args.home.expanduser(),
            args.out.expanduser(),
            Path(temp) if args.demo else state / "CodexSessionPicker",
        )
        with LocalServer(picker) as server:
            server.timeout = 1
            link = server.origin + "/#" + server.key
            print("Codex Session Picker  |  Keep this window open. Ctrl+C to stop.")
            print("Private local URL. Do not share:", link, flush=True)
            if not args.no_browser:
                webbrowser.open(link)
            try:
                while server.lock.locked() or time.monotonic() - server.active < 300:
                    server.handle_request()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
