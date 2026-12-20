#!/usr/bin/env python3
"""对话离线转换：结构化记录(JSONL) -> Obsidian 气泡 md + 附件 + 校验 + 打包。

输入每行一条 JSON：
  消息: {"kind":"message","event_seq":123,"message_id":"...","role":"user|assistant",
         "created_at":"2026-12-20T10:00:00+00:00","body":"...",
         "attachments":[{"file_uri":"sandbox://workspace/...","caption_text":null}]}
  总结: {"kind":"summary","compaction_id":53,"created_at":1797761181,
         "summary":"...","tokens_before":232110,"tokens_after":26993}
created_at 可为 ISO 字符串或 epoch 秒。总结按其发生时间插入消息流对应位置，
写成 [上下文压缩] 双折叠气泡。每次全量重写：先生成文档，再单独处理附件，
最后对账；对话文件夹内同名 .config.json 只记 chat_id、缺失清单与更新时间，
只供更新使用，打包时按 .config.json 后缀筛除。md 顶部有 [对话总览]，不算消息。
"""
import argparse, hashlib, json, os, re, shutil, sys, zipfile
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

HOME = os.path.expanduser("~")
# 个人参数在同目录 settings.json：分享给别人时只改那一份，不改代码。
_SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
try:
    with open(_SETTINGS_PATH, encoding="utf-8") as _f:
        SETTINGS = json.load(_f)
except (OSError, ValueError):
    SETTINGS = {}
USER_NAME = SETTINGS.get("user_name", "user")
ASSISTANT_NAME = SETTINGS.get("assistant_name", "muse")
ROOT_FOLDER = SETTINGS.get("root_folder", "workspace/muse2obsidian")
PACKAGE_FOLDER = SETTINGS.get("package_folder", "workspace/your_files")
SHOW_PACKAGE_FOLDER = bool(SETTINGS.get("show_package_folder", True))


def _resolve_folder(value):
    """相对路径按主目录解析；纯名字按 your_files 下的文件夹理解。"""
    v = str(value).strip().strip("/")
    if "/" in v:
        return os.path.join(HOME, v)
    return os.path.join(HOME, "workspace", "your_files", v)
HEADER_RE = re.compile(
    r"^\[(" + re.escape(USER_NAME) + "|" + re.escape(ASSISTANT_NAME) +
    r"|上下文压缩|对话总览)\] \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", re.M)
def _parse_tz(value):
    """时区参数：IANA 名（America/New_York）或固定偏移（UTC+8、+08:00、-5）。"""
    v = str(value).strip()
    try:
        return ZoneInfo(v)
    except Exception:
        pass
    m = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?", v, re.I)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(m.group(2)),
                                         minutes=int(m.group(3) or 0)))
    return _parse_tz("UTC+8")


TZ = _parse_tz(SETTINGS.get("timezone", "UTC+8"))
SANDBOX_RE = re.compile(r"(!?)\[([^\]]*)\]\(sandbox://([^)\s]+)\)")
BRACKET_MEDIA_RE = re.compile(r"\[(?:image|video|audio|file):[^\s\]]*\s+([^\]]+)\]")
SHOWN_RE = re.compile(r"\[Shown to the user as its own item:[^\]]*?,\s*([^\]]+?)\.?\]")
WIDGET_RE = re.compile(r"\[\[hatch_widget:[^\]]+\]\]")
EMBED_RE = re.compile(r"(?<!\\)!\[\[([^\]]+)\]\]")


def parse_time(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, timezone.utc)
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def fmt_time(dt):
    return dt.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")


class Converter:
    def __init__(self, name, out_root, chat_id=None):
        self.name = name
        self.chat_id = chat_id
        self.dir = os.path.join(out_root, name)
        self.att_dir = os.path.join(self.dir, "附件", name)
        self.md_path = os.path.join(self.dir, name + ".md")
        self.config_path = os.path.join(self.dir, name + ".config.json")
        self.copied = {}      # 源绝对路径 -> 附件文件名
        self.jobs = {}        # 嵌入文件名 -> {src, subdir, sender}，文档生成后单独处理
        self.missing = []     # 缺失附件 [{file, sender}]，不找回
        self.own_packages = set()  # 注释 ID 与本次对话相等的自导出包，只嵌入不复制

    @staticmethod
    def _digest(path):
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def plan_attachment(self, src, subdir=None, sender=None):
        """文档阶段只定嵌入文件名并登记附件任务，不复制文件。"""
        src = os.path.expanduser(src)
        if not os.path.isabs(src):
            src = os.path.join(HOME, src)
        src = os.path.normpath(src)
        if src in self.copied:
            return self.copied[src]
        base = os.path.basename(src)
        existing = self.attachment_files()
        clash = False
        if base in existing and os.path.isfile(src):
            clash = self._digest(src) != self._digest(os.path.join(self.att_dir, existing[base]))
        if base in self.jobs and self.jobs[base]["src"] != src and os.path.isfile(src) \
                and os.path.isfile(self.jobs[base]["src"]):
            clash = clash or self._digest(src) != self._digest(self.jobs[base]["src"])
        if clash:
            stem, ext = os.path.splitext(base)
            base = f"{stem}_{self._digest(src)[:8]}{ext}"
        self.copied[src] = base
        self.jobs.setdefault(base, {"src": src, "subdir": subdir, "sender": sender})
        return base

    def process_attachments(self):
        """附件阶段：已有的跳过，缺的从原始地址复制，拿不到记缺失。"""
        os.makedirs(self.att_dir, exist_ok=True)
        existing = self.attachment_files()
        for base, job in self.jobs.items():
            if base in existing:
                continue
            src = job["src"]
            if not os.path.isfile(src):
                entry = {"file": base, "sender": job["sender"]}
                if entry not in self.missing:
                    self.missing.append(entry)
                continue
            dest_dir = os.path.join(self.att_dir, job["subdir"]) if job["subdir"] else self.att_dir
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, base)
            if os.path.abspath(dest) != src:
                shutil.copy2(src, dest)

    def embed_for(self, path, subdir=None, sender=None):
        full = path if os.path.isabs(path) else os.path.join(HOME, path)
        if full.lower().endswith(".zip") and os.path.isfile(full) and self.chat_id:
            try:
                with zipfile.ZipFile(full) as z:
                    comment = z.comment.decode(errors="ignore").strip()
            except (zipfile.BadZipFile, OSError):
                comment = ""
            if comment == self.chat_id:  # 本对话自己导出的包：正常嵌入，不复制进附件
                name = os.path.basename(full)
                self.own_packages.add(name)
                return f"![[{name}]]"
        if os.path.isdir(full):
            return os.path.basename(path.rstrip("/"))
        name = self.plan_attachment(path, subdir, sender)
        return f"![[{name}]]"  # 缺失也照写嵌入，Obsidian 显示附件缺失

    def transform_body(self, body, sender=None):
        body = WIDGET_RE.sub("", body or "")
        # 已有嵌入先转义，避免示例嵌入被当真实引用；真实附件走下面规则重新嵌入
        body = EMBED_RE.sub(lambda m: "\\![[" + m.group(1) + "]]", body)
        body = SANDBOX_RE.sub(lambda m: self.embed_for(m.group(3), sender=sender), body)
        body = BRACKET_MEDIA_RE.sub(lambda m: self.embed_for(m.group(1).strip(), sender=sender), body)
        body = SHOWN_RE.sub(lambda m: self.embed_for(m.group(1).strip(), sender=sender), body)
        return body.strip()

    def render(self, rec):
        dt = parse_time(rec["created_at"])
        if rec["kind"] == "summary":
            head = f"[上下文压缩] {fmt_time(dt)}"
            body = re.sub(r"sandbox://([^\s)]+)", r"\1",
                          (rec.get("summary") or "").strip())
            body = EMBED_RE.sub(lambda m: "\\![[" + m.group(1) + "]]", body)
            body = WIDGET_RE.sub("", body)
            meta = []
            if rec.get("tokens_before"):
                meta.append(f"压缩前约 {rec['tokens_before']} token")
            if rec.get("tokens_after"):
                meta.append(f"压缩后约 {rec['tokens_after']} token")
            title = "上下文压缩" + (" · " + "，".join(meta) if meta else "")
            callout = "\n".join("   > " + ln if ln.strip() else "   >"
                                 for ln in body.split("\n"))
            return (f"{head}\n\n[合并转发|{title}]\n"
                    f"  上下文压缩 {fmt_time(dt)[:16]}\n"
                    f"   > [!note]- 展开上下文压缩\n{callout}\n")
        who = USER_NAME if rec.get("role") == "user" else ASSISTANT_NAME
        body = self.transform_body(rec.get("body") or "", sender=who)
        for att in rec.get("attachments") or []:
            uri = att.get("file_uri") or ""
            path = uri[len("sandbox://"):] if uri.startswith("sandbox://") else uri
            if path:
                emb = self.embed_for(path, "用户上传" if rec.get("role") == "user" else None, sender=who)
                if emb not in body:
                    body = (body + "\n\n" + emb).strip()
            cap = att.get("caption_text")
            if cap and cap not in body:
                body = (body + "\n\n" + cap).strip()
        return f"[{who}] {fmt_time(dt)}\n\n{body}\n"

    def load_state(self):
        if os.path.exists(self.config_path):
            with open(self.config_path, encoding="utf-8") as f:
                return json.load(f)
        return {}

    def run(self, records):
        """全量重写：生成文档块 -> 处理附件 -> 组总览 -> 写临时文件 -> 对账 -> 替换。"""
        os.makedirs(self.att_dir, exist_ok=True)
        prev = self.load_state()
        ordered = sorted(records, key=lambda r: (parse_time(r["created_at"]),
                                                  0 if r["kind"] == "message" else 1))
        rendered = [(r, self.render(r)) for r in ordered]
        rendered = [(r, b) for r, b in rendered
                    if b.strip().split("\n\n", 1)[-1].strip()]
        blocks = [b for _r, b in rendered]
        for b in blocks:  # 关口：每块气泡头须可被插件解析
            if not HEADER_RE.match(b):
                raise SystemExit(f"气泡头格式异常，停下不写：{b[:60]!r}")
        self.process_attachments()
        msgs = [r for r, _b in rendered if r["kind"] == "message"]
        sums = [r for r, _b in rendered if r["kind"] == "summary"]
        n_user = sum(1 for r in msgs if r.get("role") == "user")
        files = self.attachment_files()
        embeds = [e for b in blocks for e in EMBED_RE.findall(b)]
        n_att = len({e for e in embeds if e in files})
        missing = {"missing_files_muse": [], "missing_files_user": []}
        for m in self.missing:
            key = "missing_files_user" if m["sender"] == USER_NAME else "missing_files_muse"
            if m["file"] not in missing[key]:
                missing[key].append(m["file"])
        now = datetime.now(TZ)
        dates = [parse_time(r["created_at"]).astimezone(TZ) for r in msgs]
        span = (f"{dates[0]:%Y-%m-%d} 至 {dates[-1]:%Y-%m-%d}" if dates else "无")
        overview = (f"[对话总览] {fmt_time(now)}\n\n"
                    f"对话：{self.name}\n时间：{span}\n"
                    f"消息：{len(msgs)} 条（{USER_NAME} {n_user}，{ASSISTANT_NAME} {len(msgs) - n_user}），"
                    f"上下文压缩 {len(sums)} 次\n"
                    f"附件：{n_att} 个，缺失 {len(missing['missing_files_muse']) + len(missing['missing_files_user'])} 个\n"
                    f"离线更新：{now:%Y-%m-%d %H:%M}\n")
        text = "---\ntags:\n  - 聊天记录\n---\n\n" + overview + "\n" + "\n".join(blocks)
        tmp = self.md_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        cfg = {"chat_id": self.chat_id or prev.get("chat_id"),
               **missing, "updated_at": now.isoformat(timespec="seconds")}
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        audit = self.audit(tmp)
        if audit["unresolved"] or audit["sandbox_left"] or not audit["frontmatter"]:
            os.remove(tmp)
            raise SystemExit(f"对账未通过，保留旧文档：{audit['unresolved']}")
        os.replace(tmp, self.md_path)
        state = {"message_count": len(msgs), "summary_count": len(sums)}
        return state, self.audit()

    def attachment_files(self):
        """附件文件夹全部文件 {文件名: 相对路径}。"""
        out = {}
        if os.path.isdir(self.att_dir):
            for root, _dirs, fns in os.walk(self.att_dir):
                for fn in fns:
                    out[fn] = os.path.relpath(os.path.join(root, fn), self.att_dir)
        return out

    def audit(self, path=None):
        """最后对账：md 嵌入、附件文件夹、配置缺失清单三方对齐。"""
        with open(path or self.md_path, encoding="utf-8") as f:
            text = f.read()
        embeds = EMBED_RE.findall(text)
        files = self.attachment_files()
        cfg = self.load_state()
        missing_names = set(cfg.get("missing_files_muse", [])) | set(cfg.get("missing_files_user", []))
        referenced = set(embeds)
        return {"embeds": len(embeds),
                "attachments": len([e for e in referenced if e in files]),
                "headers": len(HEADER_RE.findall(text)),
                "frontmatter": text.startswith("---\ntags:\n  - 聊天记录\n---"),
                "unresolved": sorted({e for e in embeds
                                       if e not in files and e not in missing_names
                                       and e not in self.own_packages}),
                "sandbox_left": bool(SANDBOX_RE.search(text)),
                "orphans": sorted(set(files) - referenced),
                "missing_files_muse": cfg.get("missing_files_muse", []),
                "missing_files_user": cfg.get("missing_files_user", [])}

    def package(self, zip_path):
        """只打包 md 实际引用的附件，注释只写 chat_id。"""
        with open(self.md_path, encoding="utf-8") as f:
            referenced = set(EMBED_RE.findall(f.read()))
        files = self.attachment_files()
        os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            if self.chat_id:
                z.comment = self.chat_id.encode()
            z.write(self.md_path, self.name + ".md")
            for fn in sorted(referenced & set(files)):
                z.write(os.path.join(self.att_dir, files[fn]),
                        os.path.join("附件", self.name, files[fn]))
        with zipfile.ZipFile(zip_path) as z:
            bad = z.testzip()
            names = z.namelist()
        return {"zip": zip_path, "entries": len(names), "bad": bad}

    def report_text(self, state, audit, pkg_path=None):
        """报告文案由脚本生成，助手原样转述，不手写。"""
        lines = []
        lines.append(f"对话离线完成，{state['message_count']} 条消息，"
                     f"{state['summary_count']} 次上下文压缩，嵌入 {audit['embeds']} 处，"
                     f"附件 {audit['attachments']} 个")
        mm, mu = audit["missing_files_muse"], audit["missing_files_user"]
        lines.append("附件缺失：无" if not mm and not mu
                     else f"附件缺失：Muse {len(mm)}，User {len(mu)}")
        if audit["orphans"]:
            lines.append("未引用附件：" + "、".join(audit["orphans"]) + "（未打包）")
        if pkg_path and SHOW_PACKAGE_FOLDER:
            rel = os.path.relpath(os.path.dirname(os.path.abspath(pkg_path)), HOME)
            lines.append("压缩包目录：" + rel)
        return "\n".join(lines)

def load_agent_records(chat_id, before=None, exclude_last_user=False):
    """直接解析根代理的 sessions jsonl：该对话全部消息与压缩总结都在一份文件里。
    在 ~/agents 下找 user 消息 chat_context.chat_id 匹配最多的一份。"""
    import glob
    best, best_score = None, 0
    for f in glob.glob(os.path.expanduser("~/agents/*/sessions/*.jsonl")):
        score = 0
        try:
            with open(f, errors="ignore") as fh:
                for line in fh:
                    if chat_id not in line:
                        continue
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    ctx = (o.get("item") or {}).get("chat_context") or o.get("chat_context") or {}
                    if ctx.get("chat_id") == chat_id:
                        score += 1
        except OSError:
            continue
        if score > best_score:
            best, best_score = f, score
    if not best:
        raise SystemExit(f"找不到 chat_id={chat_id} 的代理记录")
    records = []
    with open(best, errors="ignore") as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") == "compaction_checkpoint":
                records.append({
                    "kind": "summary", "compaction_id": o.get("compaction_id", 0),
                    "event_seq": o.get("seq", 0) * 10,
                    "created_at": o.get("created_at"), "summary": o.get("summary") or "",
                    "tokens_before": o.get("tokens_before"),
                    "tokens_after": o.get("tokens_after")})
                continue
            it = o.get("item") or {}
            if o.get("source") != "runtime":
                continue
            if it.get("role") not in ("user", "assistant"):
                continue
            if it.get("type") == "message_parts":
                texts, atts = [], []
                for part in it.get("parts") or []:
                    if part.get("type") == "text":
                        texts.append(part.get("text") or "")
                    elif part.get("path"):
                        atts.append({"file_uri": part["path"]})
                records.append({
                    "kind": "message", "event_seq": o.get("seq", 0) * 10,
                    "role": it["role"], "created_at": o.get("created_at"),
                    "body": "\n".join(texts), "attachments": atts})
                continue
            if it.get("type") != "message":
                continue
            parts = (it.get("text") or "").split("<message_break/>")
            for i, part in enumerate(parts):
                if part.strip():
                    records.append({
                        "kind": "message", "event_seq": o.get("seq", 0) * 10 + i,
                        "role": it["role"], "created_at": o.get("created_at"),
                        "body": part.strip()})
    if exclude_last_user:
        users = [r for r in records if r["kind"] == "message" and r["role"] == "user"]
        if users:
            cut = users[-1].get("event_seq", 0)
            records = [r for r in records if r.get("event_seq", 0) < cut]
    if before:
        cut = parse_time(before)
        records = [r for r in records if parse_time(r["created_at"]) < cut]
    return records, best


def self_test():
    import tempfile
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "pic.png")
    with open(src, "wb") as f:
        f.write(b"png")
    rel = os.path.relpath(src, HOME)
    recs = [
        {"kind": "message", "event_seq": 1, "role": "user",
         "created_at": "2026-12-20T10:00:00+00:00", "body": "你好"},
        {"kind": "summary", "compaction_id": 1, "created_at": 1797761181,
         "summary": "之前的总结", "tokens_before": 100, "tokens_after": 10},
        {"kind": "message", "event_seq": 2, "role": "assistant",
         "created_at": "2026-12-20T10:01:00+00:00",
         "body": f"图在这里 ![x](sandbox://{rel}) [[hatch_widget:widget-1]]"},
        {"kind": "message", "event_seq": 3, "role": "assistant",
         "created_at": "2026-12-20T10:02:00+00:00",
         "body": "这张没了 ![x](sandbox://workspace/gone.png)"},
    ]
    c = Converter("测试对话", tmp, chat_id="test-chat-id")
    state, v = c.run(recs)
    text = open(c.md_path, encoding="utf-8").read()
    assert f"[{USER_NAME}]" in text, text
    assert "[上下文压缩]" in text and "[合并转发|上下文压缩" in text \
        and "[!note]- 展开上下文压缩" in text and "之前的总结" in text
    assert "![[pic.png]]" in text and "hatch_widget" not in text
    assert "[对话总览]" in text and f"消息：3 条（{USER_NAME} 1，{ASSISTANT_NAME} 2）" in text, text
    assert v["embeds"] == 2 and v["attachments"] == 1 and not v["unresolved"], v
    # 全量重跑：结果一致，总览不算消息
    state2, v3 = c.run(recs)
    assert state2 == state and v3["headers"] == 5, (state2, v3)
    cfg = json.load(open(c.config_path, encoding="utf-8"))
    assert set(cfg) == {"chat_id", "missing_files_muse", "missing_files_user", "updated_at"}, cfg
    assert "![[gone.png]]" in text
    assert cfg["missing_files_muse"] == ["gone.png"] and cfg["missing_files_user"] == [], cfg
    p = c.package(os.path.join(tmp, "out.zip"))
    assert zipfile.ZipFile(p["zip"]).comment.decode() == "test-chat-id"
    # 自导出包：注释 ID 相等时正常嵌入、不复制进附件、不算缺失
    own = os.path.join(tmp, "测试对话_261220-2141.zip")
    with zipfile.ZipFile(own, "w") as z:
        z.comment = b"test-chat-id"
        z.writestr("x.txt", "x")
    recs2 = recs + [{"kind": "message", "event_seq": 4, "role": "assistant",
                     "created_at": "2026-12-20T10:03:00+00:00",
                     "body": f"包 ![x](sandbox://{own})"}]
    c2 = Converter("测试对话", tmp, chat_id="test-chat-id")
    _st, v4 = c2.run(recs2)
    assert v4["embeds"] == 3 and v4["attachments"] == 1 and not v4["unresolved"], v4
    assert "测试对话_261220-2141.zip" not in c2.attachment_files()
    assert p["bad"] is None and p["entries"] == 2, p
    assert not any(n.endswith(".config.json")
                   for n in zipfile.ZipFile(p["zip"]).namelist())
    print("self-test ok", state, v, p)


def main():
    ap = argparse.ArgumentParser(description="对话离线转换")
    ap.add_argument("--input", help="JSONL 记录文件")
    ap.add_argument("--from-chat-id", help="直接解析该对话根代理的 sessions jsonl")
    ap.add_argument("--before", help="只收此时间（ISO）之前的记录")
    ap.add_argument("--name", help="对话名（描述，15字以内）")
    ap.add_argument("--out-root", default=_resolve_folder(ROOT_FOLDER))
    ap.add_argument("--exclude-last-user", action="store_true",
                    help="截到最后一条用户消息之前（请求在本对话内发出时用）")
    ap.add_argument("--package-auto", action="store_true",
                    help="自动打包到参数 package_folder/<对话名>_YYMMDD-HHmm.zip")
    ap.add_argument("--dry-run", action="store_true", help="只报告将处理多少条，不写文件")
    ap.add_argument("--package", help="打包到此 zip 路径")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not (args.input or args.from_chat_id):
        ap.error("--input 与 --from-chat-id 二选一")
    if not args.name and args.from_chat_id and os.path.isdir(args.out_root):
        for d in sorted(os.listdir(args.out_root)):
            cfg = os.path.join(args.out_root, d, d + ".config.json")
            if os.path.isfile(cfg):
                try:
                    with open(cfg, encoding="utf-8") as f:
                        if json.load(f).get("chat_id") == args.from_chat_id:
                            args.name = d
                            break
                except (OSError, ValueError):
                    continue
    if not args.name:
        ap.error("首次转换需 --name 定对话名；已转换过的按配置文件 chat_id 自动找到原文件夹")
    if args.from_chat_id:
        records, src = load_agent_records(args.from_chat_id, args.before, args.exclude_last_user)
        print(f"源记录: {src}", file=sys.stderr)
    else:
        records = []
        with open(args.input, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    c = Converter(args.name, args.out_root, chat_id=args.from_chat_id)
    if args.dry_run:
        print(json.dumps({"name": args.name, "records": len(records),
                          "messages": sum(1 for r in records if r["kind"] == "message"),
                          "summaries": sum(1 for r in records if r["kind"] == "summary")},
                         ensure_ascii=False))
        return
    state, audit = c.run(records)
    pkg = None
    pkg_path = args.package
    if args.package_auto:
        stamp = datetime.now(TZ).strftime("%y%m%d-%H%M")
        pkg_path = os.path.join(_resolve_folder(PACKAGE_FOLDER),
                                f"{args.name}_{stamp}.zip")
    if pkg_path:
        pkg = c.package(pkg_path)
    print(c.report_text(state, audit, pkg_path))
    if audit["unresolved"] or audit["sandbox_left"] or not audit["frontmatter"] \
            or (pkg and pkg["bad"]):
        print(f"停下：对账未通过 unresolved={audit['unresolved']} "
              f"sandbox={audit['sandbox_left']} headers={audit['headers']}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
