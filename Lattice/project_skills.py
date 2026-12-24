"""Skill management.

New Skills are application resources stored under the local Lattice data
directory. The project-scoped implementation remains as a compatibility path
for older databases and callers that still send ``project``.
"""
import os
import re
import tempfile
from pathlib import Path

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


def _version(path):
    if not path.is_file():
        return ""
    stat = path.stat()
    return f"{stat.st_mtime_ns}-{stat.st_size}"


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
        current = _version(path)
        if current != item.get("version", ""):
            item = db.put("skill", dict(item, version=current,
                                         description=_description(_read(path))))
        item = dict(item)
        item["path"] = path.relative_to(_global_root(db)).as_posix()
        items.append(item)
    return sorted(items, key=lambda value: value["name"].casefold())


def _global_manage(db, data):
    op = data.get("op", "list")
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
        return dict(content=content, version=_version(path), item=item)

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
            if data.get("version", "") != _version(old_path):
                raise ValueError("Skill 已被修改，请刷新后重试")
            if name != item["name"]:
                new_path = _path(db, dict(item, name=name))
                if new_path.exists():
                    raise ValueError("这个 Skill 名称已经在使用")
                _write(new_path, content)
                old_path.unlink(missing_ok=True)
                target = new_path
            else:
                _write(old_path, content)
                target = old_path
            return db.put("skill", dict(item, name=name, enabled=bool(item.get("enabled", True)),
                                        version=_version(target), description=_description(content)))
        saved = db.put("skill", dict(id=ident, name=name, enabled=bool(data.get("enabled", True)),
                                    version="", description=_description(content)))
        path = _path(db, saved)
        _write(path, content)
        return db.put("skill", dict(saved, version=_version(path)))

    if not item:
        raise ValueError("未找到 Skill，请刷新后重试")
    path = _path(db, item)
    if data.get("version", "") != _version(path):
        raise ValueError("Skill 已被修改，请刷新后重试")
    if op == "toggle" and isinstance(data.get("enabled"), bool):
        return db.put("skill", dict(item, enabled=data["enabled"]))
    if op == "remove":
        if any(item["id"] in agent.get("skill_ids", []) for agent in db.all("agent")):
            raise ValueError("仍有 Agent 绑定此 Skill，请先解除绑定或停用 Skill")
        path.unlink(missing_ok=True)
        try:
            path.parent.rmdir()
        except OSError:
            pass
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
        result.append(dict(name=item["name"], content=_read(path), version=_version(path)))
    return result
