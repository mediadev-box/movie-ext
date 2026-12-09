"""插件安装 / 卸载（P1）。

安装来源刻意收紧到「用户显式给地址」两种：

* ``url``：http(s) 直链，指向插件 zip（``https://.../myplugin.zip``）；
* ``path``：NAS 上已存在的插件目录或 zip（本地调试/离线安装）。

安全护栏：

* zip 解包做 zip-slip 校验，任何跳出目标目录的条目直接拒绝；
* 单包体积上限 50MB，解包后文件数上限 2000；
* 目标目录必须位于用户插件目录内，且必须含合法 ``plugin.json``；
* 内置插件目录只读，永不覆盖。
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

from . import paths, registry

MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_FILES = 2000


class InstallError(RuntimeError):
    """安装失败（地址不可用、包结构非法、写入失败等）。"""


def _user_plugin_dir() -> Path:
    paths.ensure_dirs()
    paths.USER_PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
    return paths.USER_PLUGIN_DIR


def _validate_manifest(plugin_dir: Path) -> Dict[str, Any]:
    mf = plugin_dir / "plugin.json"
    if not mf.is_file():
        raise InstallError("插件包缺少 plugin.json")
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise InstallError(f"plugin.json 解析失败：{exc}") from exc
    if not isinstance(data, dict) or not str(data.get("id") or "").strip():
        raise InstallError("plugin.json 缺少 id 字段")
    return data


def _safe_extract(zip_path: Path, dest: Path) -> None:
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise InstallError(f"插件包不是合法 zip：{exc}") from exc
    with zf:
        members = zf.infolist()
        if len(members) > MAX_FILES:
            raise InstallError(f"插件包文件数超过 {MAX_FILES} 上限")
        base = dest.resolve()
        for info in members:
            target = (dest / info.filename).resolve()
            try:
                target.relative_to(base)
            except ValueError as exc:
                raise InstallError(f"插件包存在越界路径：{info.filename}") from exc
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if info.file_size > MAX_ZIP_BYTES:
                raise InstallError(f"插件包内单文件过大：{info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _root_of(extracted: Path) -> Path:
    """zip 常常多包一层目录：找到真正含 plugin.json 的根。"""
    if (extracted / "plugin.json").is_file():
        return extracted
    subs = [p for p in extracted.iterdir() if p.is_dir()]
    if len(subs) == 1 and (subs[0] / "plugin.json").is_file():
        return subs[0]
    raise InstallError("插件包结构不合法：未找到 plugin.json")


def install_from_source(source: str, *, plugin_id: str = "") -> Dict[str, Any]:
    """从 url 或本地路径安装插件，返回 ``{"id":..., "path":...}``。"""
    raw = str(source or "").strip()
    if not raw:
        raise InstallError("缺少安装来源（url 或本地 path）")
    tmp_root = paths.PLUGIN_TMP_DIR
    tmp_root.mkdir(parents=True, exist_ok=True)
    work = tmp_root / f"install_{int(__import__('time').time() * 1000)}"
    work.mkdir(parents=True, exist_ok=True)
    zip_path: Optional[Path] = None
    src_dir: Optional[Path] = None

    try:
        if raw.startswith(("http://", "https://")):
            from . import net

            zip_path = work / "plugin.zip"
            try:
                net.download_to(raw, zip_path, timeout=60.0)
            except Exception as exc:  # noqa: BLE001
                raise InstallError(f"下载插件包失败：{exc}") from exc
        else:
            local = Path(raw).expanduser()
            if local.is_file():
                zip_path = local
            elif local.is_dir():
                src_dir = local
            else:
                raise InstallError(f"本地来源不存在：{raw}")

        if zip_path is not None:
            if zip_path.stat().st_size > MAX_ZIP_BYTES:
                raise InstallError("插件包超过 50MB 上限")
            _safe_extract(zip_path, work / "unzip")
            root = _root_of(work / "unzip")
        else:
            root = src_dir

        manifest = _validate_manifest(root)
        pid = str(plugin_id or manifest.get("id")).strip()
        if not pid:
            raise InstallError("无法确定插件 id")
        builtin_dir = (paths.BUILTIN_PLUGIN_DIR / pid).resolve()
        if builtin_dir.exists():
            raise InstallError(f"{pid} 是内置插件，不可覆盖安装")

        dest = _user_plugin_dir() / pid
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(root, dest)
        from . import plugins_runtime

        plugins_runtime.invalidate(pid)
        registry.forget(pid)
        rec = registry.get_plugin(pid)
        return {
            "id": pid,
            "path": str(dest),
            "plugin": rec.to_public() if rec else None,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def uninstall(plugin_id: str) -> Dict[str, Any]:
    """卸载用户插件（删除插件目录）。内置插件只允许停用。"""
    pid = str(plugin_id or "").strip()
    rec = registry.get_plugin(pid)
    if rec is None:
        raise InstallError(f"插件不存在：{pid}")
    if rec.builtin:
        raise InstallError(f"{pid} 是内置插件，不能删除（可停用）")
    target = rec.directory.resolve()
    user_root = _user_plugin_dir().resolve()
    try:
        target.relative_to(user_root)
    except ValueError as exc:
        raise InstallError("插件目录不在用户插件目录内，拒绝删除") from exc
    shutil.rmtree(target, ignore_errors=True)
    from . import plugins_runtime

    plugins_runtime.invalidate(pid)
    registry.forget(pid)
    return {"id": pid, "deleted": True, "path": str(target)}
