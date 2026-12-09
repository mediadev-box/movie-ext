#!/usr/bin/env python3
"""fpk 打包（Windows / 纯 Python 实现，等价于 packaging/fpk/build.sh + fnpack build）。

build.sh 依赖 bash / rsync / fnpack（Linux ELF），无法在 Windows 构建机上运行；
本脚本用 shutil + tarfile 复刻同一流程：

1. 组装暂存区 STAGE = <repo>/.build/fpk
   - STAGE/app/repo  ← 项目树（按 build.sh 的 rsync --exclude 清单裁剪）
   - STAGE/app/ui    ← packaging/fpk/app/ui
   - STAGE/cmd / config / wizard / ICON*.PNG / manifest
2. 暂存副本裁剪：内嵌 Node 运行时去掉 C++ 头文件、npm、doc 等非运行必需内容
3. app/ → app.tgz（tar.gz，保留 0644/0755 权限位）
4. STAGE → dist/movie-ext-<VERSION>.fpk（tar），并输出同名 .sha256

用法：
    python tools/build_fpk.py [--out D:/fnOS/dist] [--stage-only]
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import shutil
import stat
import sys
import tarfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FPK_DIR = REPO / "packaging" / "fpk"

# 与 build.sh 的 rsync --exclude 保持一致（相对 repo 根的路径）
EXCLUDE_DIRS = {
    ".venv", "__pycache__", ".git", "dist", "logs", "state",
    ".release", ".agents", ".build", "node_modules",
    # 开发机本地备份/缓存不进分发包：backup 内含旧内核带 node 的全量副本，
    # 曾使包体积虚高到 89MB / 3398 文件，直接拖慢应用中心上传与解包。
    "backup", ".pytest_cache",
}
EXCLUDE_PATH_PREFIXES = (
    "packaging/fpk/.build",
    "spider-runner/android",
    "spider-runner/no_android",
    "proxy/assets/guard",
    "proxy/assets/spiders",
    "proxy/assets/guard-engine",
    "jar",
    # Node 运行时不再内置：安装/升级时由 deploy/ensure_node.sh 检测机器上已有的
    # Node（系统 PATH / 应用中心 nodejs / 插件私有目录），都没有才自动下载。
    # 源码树里的内置运行时（约 214MB / 4748 文件）在此直接排除，不进镜像。
    "kernel/hongguo/node",
)
EXCLUDE_FILES = {
    ".DS_Store", "FORUM_POST.md", "FORUM_POST_CHANGELOG.md", "RELEASING.md",
    # 仓库根的 moo.json 是「应用源索引」（Moo / 客户端按仓库地址读取），
    # 里面记着本包的 download_url/sha256；打进包里必然自相矛盾（包哈希会随它变化），
    # 因此不随包发布。
    "moo.json",
    "proxy/no_android_router.py",
    "proxy/local.json", "proxy/hongguo_local.json",
    # 内核运行时生成的密钥/口令（本地跑 selftest 或内核时就会写出来）：
    # 里面是 bootstrap key、admin_token 和 device_id，一对一的私人凭据，
    # 绝不能跟着镜像发到别人机器上。目标机首次启动会自己生成。
    "kernel/hongguo/server/config/apikeys.json",
    "kernel/hongguo/server/src/server/config/apikeys.json",
}
EXCLUDE_GLOBS = ("*.pyc", "*.fpk", "*.apk", "FORUM_RELEASE_*.md", "_pytest*.log", "_build*.log",
                 # 本地改样式/排查时留下的备份文件，绝不能进分发镜像
                 "*.bak*", "*.orig*", "*.rej")

# Node 运行时不再随包发布：安装脚本先复用机器上已有的 Node（系统 PATH / 应用中心
# nodejs / 插件私有），全部缺失时按锁定版本自动下载安装。这里只保留目录常量，
# 供构建期兜底校验使用（占位裁剪逻辑已随内置方案一起移除）。
KERNEL_NODE_DIR = ("kernel", "hongguo", "node")

EXEC_SUFFIX = (".sh",)
EXEC_NAMES = {"node"}
EXEC_PREFIX_DIRS = ("cmd/", "app/repo/deploy/")


def _excluded(rel: str, name: str) -> bool:
    # 两种写法都认：裸文件名（".DS_Store"）和相对仓库根的路径
    # （"kernel/hongguo/server/config/apikeys.json"）。以前只比对文件名，
    # 带路径的条目等于没写 —— 内核的 apikeys.json 就是这么混进镜像的。
    if name in EXCLUDE_FILES or rel in EXCLUDE_FILES:
        return True
    for g in EXCLUDE_GLOBS:
        if fnmatch.fnmatch(name, g):
            return True
    for pref in EXCLUDE_PATH_PREFIXES:
        if rel == pref or rel.startswith(pref + "/"):
            return True
    return False


def copy_repo_tree(src: Path, dst: Path) -> int:
    """按排除清单复制项目树，返回复制的文件数。"""
    n = 0
    for root, dirs, files in os.walk(src):
        rel_root = Path(root).relative_to(src).as_posix()
        if rel_root == ".":
            rel_root = ""
        dirs[:] = [
            d for d in dirs
            if d not in EXCLUDE_DIRS
            and not _excluded(f"{rel_root}/{d}".lstrip("/"), d)
        ]
        target = dst / rel_root if rel_root else dst
        target.mkdir(parents=True, exist_ok=True)
        for f in files:
            rel = f"{rel_root}/{f}".lstrip("/")
            if _excluded(rel, f):
                continue
            shutil.copy2(os.path.join(root, f), target / f)
            n += 1
    return n


def strip_bundled_node(stage_repo: Path) -> tuple[int, int]:
    """确认暂存副本已不含内嵌 Node 运行时，返回源码树中被排除的 (文件数, 字节)。

    Node 运行时改由安装脚本保障（复用机器已有 Node，缺失时自动下载安装），镜像
    不再携带 ``kernel/hongguo/node``。这里只做兜底校验：一旦排除清单被改动导致
    运行时重新混进镜像，构建直接失败，而不是悄悄产出超大包。
    """
    src = REPO.joinpath(*KERNEL_NODE_DIR)
    files = size = 0
    if src.is_dir():
        for f in src.rglob("*"):
            if f.is_file():
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
                files += 1
    leaked = stage_repo.joinpath(*KERNEL_NODE_DIR)
    if leaked.exists():
        raise RuntimeError(
            f"内嵌 Node 运行时不应随包发布，请检查 EXCLUDE_PATH_PREFIXES：{leaked}")
    return files, size


# 运行时才会生成、且**必须**只属于本机的文件：出现即说明打包把私人凭据带出去了。
# 按「路径后缀」判定：同一份 keystore 在不同启动目录下会落到两个位置。
RUNTIME_SECRETS = (
    "config/apikeys.json",
)


def assert_no_runtime_secrets(stage_repo: Path) -> None:
    hits = []
    for p in stage_repo.rglob("apikeys.json"):
        rel = p.relative_to(stage_repo).as_posix()
        if any(rel.endswith(s) for s in RUNTIME_SECRETS):
            hits.append(rel)
    if hits:
        raise RuntimeError(
            "运行时凭据文件不应随包发布（请加入 EXCLUDE_FILES）：" + "，".join(hits))


def make_manifest() -> str:
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip().splitlines()[0].strip()
    parts = version.split(".")
    if len(parts) >= 3:
        # 与 build.sh 的 sed -E 's/([0-9]+\.[0-9]+\.[0-9]+).*/\1/' 对齐
        third = "".join(ch for ch in parts[2] if ch.isdigit())
        manifest_ver = ".".join(parts[:2] + [third or "0"])
    else:
        manifest_ver = version
    tpl = (FPK_DIR / "manifest.in").read_text(encoding="utf-8")
    return tpl.replace("@VERSION@", manifest_ver), version


def _is_exec(arc: str) -> bool:
    if arc.startswith(EXEC_PREFIX_DIRS):
        return True
    if arc.endswith(EXEC_SUFFIX):
        return True
    return arc.rsplit("/", 1)[-1] in EXEC_NAMES


def tar_dir(tar: tarfile.TarFile, base: Path, arc_prefix: str = "") -> int:
    """把 base 目录写入 tar，保留可执行位。"""
    n = 0
    for root, dirs, files in os.walk(base):
        dirs.sort()
        rel_root = Path(root).relative_to(base).as_posix()
        if rel_root == ".":
            rel_root = ""
        # 目录条目（含 arc_prefix 指定的顶层目录），mode 与官方 fnpack 产物一致
        dir_arc = f"{arc_prefix}{rel_root}".strip("/")
        if dir_arc:
            info = tarfile.TarInfo(dir_arc)
            info.type = tarfile.DIRTYPE
            info.mode = 0o705
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = int(time.time())
            tar.addfile(info)
        for f in sorted(files):
            full = Path(root) / f
            arc = f"{arc_prefix}{rel_root}/{f}".lstrip("/") if rel_root else f"{arc_prefix}{f}".lstrip("/")
            info = tar.gettarinfo(str(full), arcname=arc)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            if _is_exec(arc):
                info.mode = 0o755
            elif info.isdir():
                info.mode = 0o755
            else:
                info.mode = 0o644
            with open(full, "rb") as fh:
                tar.addfile(info, fh)
            n += 1
    return n


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build(stage_only: bool, out_dir: Path) -> Path | None:
    stage = REPO / ".build" / "fpk"
    if stage.exists():
        shutil.rmtree(stage)
    app_repo = stage / "app" / "repo"
    app_ui = stage / "app" / "ui"
    app_repo.mkdir(parents=True)
    app_ui.mkdir(parents=True)

    print(f"[fpk] 组装暂存区 {stage}")
    n_repo = copy_repo_tree(REPO, app_repo)
    print(f"[fpk] 项目树: {n_repo} 个文件")

    removed, saved = strip_bundled_node(app_repo)
    print(f"[fpk] 未内置 Node 运行时: 已排除 {removed} 个文件, 少打 {saved / 1024 / 1024:.1f} MB")
    assert_no_runtime_secrets(app_repo)

    shutil.copytree(FPK_DIR / "app" / "ui", app_ui, dirs_exist_ok=True)
    # fnpack 会把 config/ 一并放入 app.tgz（官方样本 app.tgz 顶层含 config），保持一致
    if (FPK_DIR / "config").is_dir():
        shutil.copytree(FPK_DIR / "config", stage / "app" / "config", dirs_exist_ok=True)

    manifest, version = make_manifest()
    (stage / "manifest").write_text(manifest, encoding="utf-8")
    for icon in ("ICON.PNG", "ICON_256.PNG"):
        src = FPK_DIR / icon
        if src.is_file():
            shutil.copy2(src, stage / icon)
    for sub in ("cmd", "config", "wizard"):
        src = FPK_DIR / sub
        if src.is_dir():
            shutil.copytree(src, stage / sub, dirs_exist_ok=True)
            for f in (stage / sub).rglob("*"):
                if f.is_file():
                    f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[fpk] 骨架就绪, version={version}")
    print(f"[fpk] stage-only={stage_only}")

    app_tgz = stage / "app.tgz"
    print("[fpk] 生成 app.tgz ...")
    with tarfile.open(app_tgz, "w:gz", compresslevel=6) as t:
        n_app = tar_dir(t, stage / "app")
    print(f"[fpk] app.tgz 完成: {n_app} 个成员, {app_tgz.stat().st_size / 1024 / 1024:.1f} MB")
    # 官方 fnpack 不变量：manifest.checksum 等于 app.tgz 字节内容的 MD5
    import hashlib as _hashlib
    _digest = _hashlib.md5(app_tgz.read_bytes()).hexdigest()
    manifest = manifest.rstrip("\n") + f"\nchecksum              = {_digest}\n"
    (stage / "manifest").write_text(manifest, encoding="utf-8")
    print(f"[fpk] manifest.checksum = {_digest}")

    if stage_only:
        print(f"[fpk] 仅组装，未打包: {stage}")
        return None

    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / f"movie-ext-{version}.fpk"
    print(f"[fpk] 生成 {final.name} ...")
    # 官方 fnpack 产物：外层 gzip 压缩的 PAX tar（未压缩的裸 tar 会被应用中心判定为无效包）
    with tarfile.open(final, "w:gz", compresslevel=9) as fpk:
        # 与官方样本一致的成员顺序：app.tgz 在最前，manifest/ICON 在后
        info = fpk.gettarinfo(str(app_tgz), arcname="app.tgz")
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        info.mode = 0o644
        with open(app_tgz, "rb") as fh:
            fpk.addfile(info, fh)
        for sub in ("cmd", "config", "wizard"):
            if (stage / sub).is_dir():
                tar_dir(fpk, stage / sub, arc_prefix=f"{sub}/")
        for name in ("ICON.PNG", "ICON_256.PNG", "manifest"):
            src = stage / name
            if src.is_file():
                info = fpk.gettarinfo(str(src), arcname=name)
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                info.mode = 0o644
                with open(src, "rb") as fh:
                    fpk.addfile(info, fh)

    digest = sha256_of(final)
    (final.parent / f"{final.name}.sha256").write_text(f"{digest}  {final.name}\n", encoding="utf-8")
    print(f"[fpk] 打包完成: {final} ({final.stat().st_size / 1024 / 1024:.1f} MB)")
    print(f"[fpk] sha256: {digest}")
    return final


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "dist"))
    ap.add_argument("--stage-only", action="store_true")
    args = ap.parse_args()
    build(args.stage_only, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
