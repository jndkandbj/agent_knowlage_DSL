"""Skill management.

New Skills are application resources stored under the local Lattice data
directory. The project-scoped implementation remains as a compatibility path
for older databases and callers that still send ``project``.
"""
import base64
import hashlib
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from pathlib import PurePosixPath

import engine
from catalog import field


def _global_root(db):
    root = Path(db.path).parent / "skills"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_name(value):
    name = field({"name": value}, "name", 120).strip()
    if (not name or name in (".", "..") or "/" in name or "\\" in name or
            any(ch in name for ch in '<>:"|?*') or name.endswith((".", " ")) or
            name.upper() in {"CON", "PRN", "AUX", "NUL"} or
            re.fullmatch(r"COM[1-9]|LPT[1-9]", name.upper())):
        raise ValueError("请使用有效的 Skill 名称")
    return name


def _path(db, item):
    root = _global_root(db).resolve()
    target = (root / item["name"] / "SKILL.md").resolve()
    if not target.is_relative_to(root):
        raise ValueError("Skill 路径无效")
    return target


def _skill_dir(db, item):
    path = _path(db, item)
    return path.parent


def _version(path):
    if not path.exists():
        return ""
    if path.is_file():
        stat = path.stat()
        return f"{stat.st_mtime_ns}-{stat.st_size}"
    digest = hashlib.sha256()
    for child in sorted((p for p in path.rglob("*") if p.is_file()),
                        key=lambda p: p.relative_to(path).as_posix().casefold()):
        rel = child.relative_to(path).as_posix().encode("utf-8")
        digest.update(len(rel).to_bytes(4, "big")); digest.update(rel)
        with child.open("rb") as stream:
            for block in iter(lambda: stream.read(65536), b""):
                digest.update(block)
    return digest.hexdigest()


def _zip_files(encoded):
    if not isinstance(encoded, str) or len(encoded) > 18 * 1024 * 1024:
        raise ValueError("ZIP 文件过大，压缩包最多 12 MiB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, base64.binascii.Error):
        raise ValueError("无效的 ZIP 文件数据") from None
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError("压缩包最多 12 MiB")
    try:
        archive = zipfile.ZipFile(__import__("io").BytesIO(raw))
    except (zipfile.BadZipFile, OSError):
        raise ValueError("无法打开 ZIP 压缩包") from None
    with archive:
        entries = archive.infolist()
        if not entries or len(entries) > 500:
            raise ValueError("压缩包必须包含 1 至 500 个文件")
        total = 0
        seen = set()
        result = {}
        for info in entries:
            name = info.filename.replace("\\", "/")
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            is_dir = info.is_dir() or file_type == stat.S_IFDIR
            parts = name[:-1].split("/") if is_dir and name.endswith("/") else name.split("/")
            if (name.startswith("/") or not parts or any(p in ("", ".", "..") for p in parts)
                    or "\0" in name or file_type not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ValueError("压缩包含有不安全的路径或符号链接")
            for part in parts:
                stem = part.split(".", 1)[0].upper()
                if (any(ord(ch) < 32 or ch in '<>:"|?*' for ch in part)
                        or part.endswith((".", " "))
                        or stem in {"CON", "PRN", "AUX", "NUL"}
                        or re.fullmatch(r"(?:COM|LPT)[1-9¹²³]", stem)):
                    raise ValueError("压缩包含有 Windows 不支持的文件名")
            if info.flag_bits & 1:
                raise ValueError("不支持带密码的压缩包")
            rel = PurePosixPath(*parts)
            key = rel.as_posix().casefold()
            if key in seen:
                raise ValueError("压缩包含有重复路径")
            seen.add(key)
            if is_dir:
                continue
            total += info.file_size
            if info.file_size > 16 * 1024 * 1024 or total > 64 * 1024 * 1024:
                raise ValueError("解压内容最多 64 MiB，单个文件最多 16 MiB")
            if info.file_size > max(1024 * 1024, info.compress_size * 250):
                raise ValueError("压缩包的解压比例异常")
            try:
                data = archive.read(info)
            except (RuntimeError, zipfile.BadZipFile, OSError):
                raise ValueError("压缩包文件无法读取") from None
            if len(data) != info.file_size:
                raise ValueError("压缩包文件大小不匹配")
            result[rel.as_posix()] = data
        return result


def decode_archive(encoded):
    """Decode a bounded ZIP archive into safe relative file names and bytes."""
    return _zip_files(encoded)


def archive_root(files):
    """Remove one common wrapper directory used by many ZIP exports."""
    names = list(files)
    first = {PurePosixPath(name).parts[0] for name in names if PurePosixPath(name).parts}
    if len(first) == 1 and all(len(PurePosixPath(name).parts) > 1 for name in names):
        wrapper = next(iter(first))
        return {PurePosixPath(name).relative_to(wrapper).as_posix(): content
                for name, content in files.items()}
    return files


def _extract_files(files, destination):
    destination.mkdir(parents=True, exist_ok=False)
    for relative, data in files.items():
        target = destination.joinpath(*PurePosixPath(relative).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _import_skill_zip(db, data):
    files = _zip_files(data.get("archive"))
    skill_docs = [name for name in files if PurePosixPath(name).name.casefold() == "skill.md"]
    if len(skill_docs) != 1:
        raise ValueError("每个 Skill 压缩包必须且只能包含一个 SKILL.md")
    doc = PurePosixPath(skill_docs[0])
    selected = {PurePosixPath(name).relative_to(doc.parent).as_posix(): content
                for name, content in files.items()
                if PurePosixPath(name).is_relative_to(doc.parent)}
    selected = {("SKILL.md" if name.casefold() == "skill.md" else name): content
                for name, content in selected.items()}
    if "skill.md" not in {name.casefold(): name for name in selected}:
        raise ValueError("SKILL.md 文件名无效")
    skill_file = next(content for name, content in selected.items() if name.casefold() == "skill.md")
    try:
        content = skill_file.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("SKILL.md 必须是 UTF-8 文本") from None
    if not content.strip() or "\0" in content or len(skill_file) > engine._MAX_FILE:
        raise ValueError("SKILL.md 不能为空，且最多 1 MiB")
    fallback = doc.parent.name or Path(data.get("filename", "skill.zip")).stem
    name = _safe_name(data.get("name") or fallback)
    if any(other["name"].casefold() == name.casefold() for other in db.all("skill")):
        raise ValueError("这个 Skill 名称已经在使用")
    item = db.put("skill", dict(name=name, enabled=True, version="", description=_description(content)))
    target = _skill_dir(db, item)
    temp = target.with_name(target.name + ".importing")
    try:
        _extract_files(selected, temp)
        temp.replace(target)
        item = db.put("skill", dict(item, version=_version(target),
                                     description=_description(content)))
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        db.remove("skill", item["id"])
        raise
    return dict(item, path=f"{name}/SKILL.md", files=len(selected))


def _read(path):
    try:
        return engine._read(path)
    except (OSError, ValueError):
        raise ValueError("Skill 文件不存在或不是有效的 UTF-8 文本") from None


def _description(content):
    for line in content.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:180]
    return ""


def _write(path, content):
    if len(content.encode("utf-8")) > engine._MAX_FILE or "\0" in content:
        raise ValueError("Skill 指南最多 1 MiB，且必须是文本")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temp = Path(out.name)
            out.write(content.encode("utf-8"))
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def _global_items(db):
    items = []
    for item in db.all("skill"):
        path = _path(db, item)
        if not path.is_file():
            continue
        current = _version(path.parent)
        if current != item.get("version", ""):
            item = db.put("skill", dict(item, version=current,
                                         description=_description(_read(path))))
        item = dict(item)
        item["path"] = path.relative_to(_global_root(db)).as_posix()
        items.append(item)
    return sorted(items, key=lambda value: value["name"].casefold())


def _global_manage(db, data):
    op = data.get("op", "list")
    if op == "import_zip":
        return _import_skill_zip(db, data)
    if op == "list":
        users = {item["id"]: sum(item["id"] in a.get("skill_ids", [])
                                  for a in db.all("agent")) for item in db.all("skill")}
        return dict(items=[dict(item, users=users.get(item["id"], 0))
                           for item in _global_items(db)], root=str(_global_root(db)))

    ident = data.get("id")
    item = db.get("skill", ident) if ident else None
    if op == "get":
        if not item:
            raise ValueError("未找到 Skill，请刷新后重试")
        path = _path(db, item)
        content = _read(path)
        return dict(content=content, version=_version(path.parent), item=item)

    if op == "save":
        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("请填写有效的 Skill 指南")
        name = _safe_name(data.get("name", item.get("name") if item else ""))
        duplicate = next((other for other in db.all("skill")
                          if other["name"].casefold() == name.casefold() and
                          (not item or other["id"] != item["id"])), None)
        if duplicate:
            raise ValueError("这个 Skill 名称已经在使用")
        if item:
            old_path = _path(db, item)
            if data.get("version", "") != _version(old_path.parent):
                raise ValueError("Skill 已被修改，请刷新后重试")
            if name != item["name"]:
                new_dir = _skill_dir(db, dict(item, name=name))
                if new_dir.exists():
                    raise ValueError("这个 Skill 名称已经在使用")
                old_dir = _skill_dir(db, item)
                old_dir.rename(new_dir)
                target = new_dir / "SKILL.md"
                _write(target, content)
            else:
                _write(old_path, content)
                target = old_path
            return db.put("skill", dict(item, name=name, enabled=bool(item.get("enabled", True)),
                                        version=_version(target.parent), description=_description(content)))
        saved = db.put("skill", dict(id=ident, name=name, enabled=bool(data.get("enabled", True)),
                                    version="", description=_description(content)))
        path = _path(db, saved)
        _write(path, content)
        return db.put("skill", dict(saved, version=_version(path.parent)))

    if not item:
        raise ValueError("未找到 Skill，请刷新后重试")
    path = _path(db, item)
    if data.get("version", "") != _version(path.parent):
        raise ValueError("Skill 已被修改，请刷新后重试")
    if op == "toggle" and isinstance(data.get("enabled"), bool):
        return db.put("skill", dict(item, enabled=data["enabled"]))
    if op == "remove":
        if any(item["id"] in agent.get("skill_ids", []) for agent in db.all("agent")):
            raise ValueError("仍有 Agent 绑定此 Skill，请先解除绑定或停用 Skill")
        shutil.rmtree(path.parent, ignore_errors=True)
        db.remove("skill", item["id"])
        return True
    raise ValueError("无效的 Skill 操作")


def disabled_files(db, root):
    """Compatibility helper for project-scoped Skills."""
    prefs = db.get("skill_prefs", os.path.normcase(str(root)), True)
    return {root / name for name in prefs.get("disabled", [])}


def _project_manage(db, data):
    root = engine.project_root(field(data, "project", 4096))
    disabled = disabled_files(db, root)
    op = data.get("op")
    if op == "list":
        items, active = [], set()
        for path in engine.skill_files(root):
            name = path.parent.name
            enabled = path not in disabled
            items.append(dict(name=name, source=path.parent.parent.relative_to(root).as_posix(),
                              version=_version(path), enabled=enabled, shadowed=enabled and name in active))
            if enabled:
                active.add(name)
        return dict(project=str(root), items=sorted(items, key=lambda item: item["name"].casefold()))

    source = data.get("source", engine.SKILL_DIRS[0])
    name = field(data, "name", 255)
    if source not in engine.SKILL_DIRS or name != data["name"] or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError("请使用单个 Skill 目录名")
    relative = f"{source}/{name}/SKILL.md"
    path = engine._path(root, relative)
    version = _version(path)
    if op == "get" and version:
        return dict(content=engine._read(path), version=version)

    def check_version():
        if engine._path(root, relative) != path or _version(path) != data.get("version", ""):
            raise ValueError("同名 Skill 已存在或文件已变更，请刷新后重试")

    if op == "save":
        content = data.get("content")
        if not isinstance(content, str) or not content.strip() or "\0" in content:
            raise ValueError("请填写有效的 Skill 指南")
        check_version()
        engine._write(root, relative, content, lambda _: check_version())
        return dict(version=_version(path))
    if not version:
        raise ValueError("未找到 Skill，请刷新后重试")
    check_version()
    if op == "remove":
        path.unlink()
        disabled.discard(path)
    elif op == "toggle" and isinstance(data.get("enabled"), bool):
        if data["enabled"]:
            disabled.discard(path)
        else:
            disabled.add(path)
    else:
        raise ValueError("无效的 Skill 操作")
    db.put("skill_prefs", dict(id=os.path.normcase(str(root)),
                               disabled=sorted(p.relative_to(root).as_posix() for p in disabled)))
    return True


def manage(db, data):
    """Manage global Skills, with a compatibility path for old project calls."""
    return _project_manage(db, data) if data.get("project") else _global_manage(db, data)


def load_for_agent(db, skill_ids):
    """Return enabled global Skill documents bound to an Agent."""
    result = []
    for ident in skill_ids or []:
        item = db.get("skill", ident)
        if not isinstance(item, dict):
            continue
        if not item.get("enabled", True):
            continue
        path = _path(db, item)
        if not path.is_file():
            continue
        resources = {}
        total = 0
        for child in sorted(path.parent.rglob("*"), key=lambda p: p.as_posix().casefold()):
            if not child.is_file() or child == path or child.is_symlink():
                continue
            rel = child.relative_to(path.parent).as_posix()
            try:
                raw = child.read_bytes()
                text = raw.decode("utf-8-sig")
            except (OSError, UnicodeDecodeError):
                continue
            if "\0" in text or len(raw) > 256 * 1024 or total + len(raw) > 2 * 1024 * 1024:
                continue
            resources[rel] = text
            total += len(raw)
        result.append(dict(name=item["name"], content=_read(path), files=resources,
                           version=_version(path.parent)))
    return result
