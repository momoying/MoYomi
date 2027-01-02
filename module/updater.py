"""GitHub Releases update checks and the detached update helper."""

from __future__ import annotations

import argparse
from collections import deque
import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Optional


GITHUB_REPOSITORY = "momoying/MoYomi"
LATEST_RELEASE_URL = f"https://github.com/{GITHUB_REPOSITORY}/releases/latest"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
UPDATE_STATE_PATH = PROJECT_ROOT / "config" / "update_state.json"
VERSION_METADATA_PATH = PROJECT_ROOT / ".moyomi-version.json"
REQUEST_TIMEOUT_SECONDS = 8
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 64 * 1024
PROGRESS_REPORT_INTERVAL_SECONDS = 0.1
_VERSION_PATTERN = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_ALLOWED_DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com"}
_PROTECTED_ROOTS = {
    ".git",
    ".venv",
    "config",
    "models",
    "error_screenshots",
    "__pycache__",
}
_PROTECTED_FILES = {".env"}
_REQUIRED_FILES = {"ui.py", "requirements.txt", "module/updater.py"}
_PATCH_METADATA_PATH = ".moyomi-update.json"
_BASE_PYTHON_PACKAGES = frozenset({"pip", "setuptools", "wheel"})
_LEGACY_OCR_MODEL_DIRS = (
    "ch_PP-OCRv4_det_infer",
    "ch_PP-OCRv4_rec_infer",
    "ch_ppocr_mobile_v2.0_cls_infer",
)
_OPENCV_CONFLICT_PACKAGES = frozenset({"opencv-python", "opencv-contrib-python"})


def _installed_version_at(root: Path = PROJECT_ROOT) -> str:
    try:
        metadata = json.loads((Path(root) / ".moyomi-version.json").read_text(encoding="utf-8"))
        version = metadata.get("version") if isinstance(metadata, dict) else None
        if isinstance(version, str) and _VERSION_PATTERN.fullmatch(version):
            return version
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    # Source checkouts without release metadata are development builds.
    return "0.0.0"


def _installed_version() -> str:
    try:
        metadata = json.loads(VERSION_METADATA_PATH.read_text(encoding="utf-8"))
        version = metadata.get("version") if isinstance(metadata, dict) else None
        if isinstance(version, str) and _VERSION_PATTERN.fullmatch(version):
            return version
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    # Source checkouts without release metadata are development builds.
    return "0.0.0"


APP_VERSION = _installed_version()
APP_VERSION_LABEL = "开发版" if APP_VERSION == "0.0.0" else APP_VERSION


def is_git_checkout(root: Path = PROJECT_ROOT) -> bool:
    """判断当前程序目录是否为 Git 开发仓库（存在 .git 目录或文件）。"""
    return (root / ".git").exists()


class UpdateError(RuntimeError):
    """Raised when an update cannot be checked, prepared, or installed."""


class UpdateCancelledError(UpdateError):
    """Raised when the user cancels an in-progress update download."""


@dataclass(frozen=True)
class DownloadProgress:
    stage: str
    downloaded: int = 0
    total: Optional[int] = None
    speed_bps: float = 0.0


@dataclass(frozen=True)
class RedundantDependencies:
    packages: tuple[str, ...] = ()
    model_dirs: tuple[str, ...] = ()
    estimated_bytes: int = 0

    @property
    def has_items(self) -> bool:
        return bool(self.packages or self.model_dirs)


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    name: str
    notes: str
    page_url: str
    ota_url: str
    full_url: str


@dataclass(frozen=True)
class PreparedUpdate:
    archive_path: Path
    temporary_dir: Path
    incremental: bool
    changed_files: int


def parse_version(value: str) -> Optional[tuple[int, int, int]]:
    match = _VERSION_PATTERN.fullmatch(str(value).strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    candidate_version = parse_version(candidate)
    current_version = parse_version(current)
    return bool(
        candidate_version is not None
        and current_version is not None
        and candidate_version > current_version
    )


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        headers={
            "Accept": "text/html,application/zip;q=0.9,*/*;q=0.8",
            "User-Agent": f"MoYomi/{APP_VERSION}",
        },
    )


def check_for_update(
    *,
    opener: Callable[..., Any] = urllib.request.urlopen,
    current_version: str = APP_VERSION,
) -> Optional[ReleaseInfo]:
    """Resolve GitHub's public latest-release redirect without using its API."""
    try:
        with opener(_request(LATEST_RELEASE_URL), timeout=REQUEST_TIMEOUT_SECONDS) as response:
            final_url = response.geturl()
    except Exception as exc:
        raise UpdateError(f"无法连接 GitHub：{exc}") from exc

    parsed_url = urllib.parse.urlparse(final_url)
    expected_prefix = f"/{GITHUB_REPOSITORY}/releases/tag/"
    if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
        raise UpdateError("GitHub 返回了无效的 Release 地址")
    if not parsed_url.path.lower().startswith(expected_prefix.lower()):
        raise UpdateError("仓库尚未发布正式 Release")
    tag_name = urllib.parse.unquote(parsed_url.path[len(expected_prefix) :]).strip("/")
    parsed = parse_version(tag_name)
    if parsed is None or not tag_name.startswith("v"):
        raise UpdateError("最新 Release 标签必须使用 v1.2.3 格式")
    if not is_newer_version(tag_name, current_version):
        return None

    page_url = f"https://github.com/{GITHUB_REPOSITORY}/releases/tag/{tag_name}"
    quoted_tag = urllib.parse.quote(tag_name, safe="")
    current_parsed = parse_version(current_version)
    ota_url = ""
    if current_parsed is not None and current_parsed != (0, 0, 0):
        current_tag = f"v{current_version.lstrip('v')}"
        ota_name = f"MoYomi-OTA-{current_tag}_{tag_name}.zip"
        ota_url = (
            f"https://github.com/{GITHUB_REPOSITORY}/releases/download/"
            f"{quoted_tag}/{urllib.parse.quote(ota_name, safe='')}"
        )
    full_name = f"MoYomi-Full-{tag_name}.zip"
    full_url = (
        f"https://github.com/{GITHUB_REPOSITORY}/releases/download/"
        f"{quoted_tag}/{urllib.parse.quote(full_name, safe='')}"
    )
    return ReleaseInfo(
        version=".".join(str(part) for part in parsed),
        tag_name=tag_name,
        name=tag_name,
        notes="请点击“打开发布页”查看完整更新说明。",
        page_url=page_url,
        ota_url=ota_url,
        full_url=full_url,
    )


def _validate_download_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_DOWNLOAD_HOSTS:
        raise UpdateError("Release 下载地址不是受信任的 GitHub HTTPS 地址")


def _read_limited(
    response: Any,
    limit: int,
    label: str,
    *,
    stage: str = "",
    progress_callback: Optional[Callable[[DownloadProgress], None]] = None,
    cancel_event: Any = None,
) -> bytes:
    raw_length = response.headers.get("Content-Length") if hasattr(response, "headers") else None
    total: Optional[int] = None
    if raw_length is not None:
        try:
            parsed_length = int(raw_length)
        except (TypeError, ValueError):
            parsed_length = 0
        if parsed_length > limit:
            raise UpdateError(f"{label}超过大小限制")
        if parsed_length > 0:
            total = parsed_length

    if cancel_event is not None and cancel_event.is_set():
        raise UpdateCancelledError("已取消下载更新")
    if progress_callback is not None:
        progress_callback(DownloadProgress(stage=stage, downloaded=0, total=total, speed_bps=0.0))

    chunks = bytearray()
    started_at = time.monotonic()
    last_reported_at = started_at
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("已取消下载更新")
        chunk = response.read(min(DOWNLOAD_CHUNK_BYTES, limit + 1 - len(chunks)))
        if not chunk:
            break
        chunks.extend(chunk)
        if len(chunks) > limit:
            raise UpdateError(f"{label}超过大小限制")
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("已取消下载更新")
        if progress_callback is not None:
            now = time.monotonic()
            if now - last_reported_at >= PROGRESS_REPORT_INTERVAL_SECONDS:
                elapsed = max(now - started_at, 1e-3)
                progress_callback(
                    DownloadProgress(
                        stage=stage,
                        downloaded=len(chunks),
                        total=total,
                        speed_bps=len(chunks) / elapsed,
                    )
                )
                last_reported_at = now
    if progress_callback is not None:
        elapsed = max(time.monotonic() - started_at, 1e-3)
        progress_callback(
            DownloadProgress(
                stage=stage,
                downloaded=len(chunks),
                total=total,
                speed_bps=len(chunks) / elapsed,
            )
        )
    return bytes(chunks)


def _read_patch_metadata(archive: zipfile.ZipFile) -> Optional[dict[str, Any]]:
    files = [member for member in archive.infolist() if not member.is_dir()]
    if not files:
        return None
    first_parts = {PurePosixPath(member.filename).parts[0] for member in files}
    if len(first_parts) != 1:
        return None
    wrapper = next(iter(first_parts))
    metadata_name = f"{wrapper}/{_PATCH_METADATA_PATH}"
    if metadata_name not in archive.namelist():
        return None
    try:
        metadata = json.loads(archive.read(metadata_name).decode("utf-8"))
    except (KeyError, UnicodeDecodeError, ValueError) as exc:
        raise UpdateError("增量更新清单无效") from exc
    if not isinstance(metadata, dict) or metadata.get("kind") not in {"incremental", "incremental-v2"}:
        raise UpdateError("增量更新清单格式无效")
    deleted = metadata.get("deleted")
    files = metadata.get("files")
    if not isinstance(deleted, list) or not all(isinstance(path, str) for path in deleted):
        raise UpdateError("增量更新删除清单无效")
    if not isinstance(files, dict) or not all(
        isinstance(path, str)
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest)
        for path, digest in files.items()
    ):
        raise UpdateError("增量更新文件清单无效")
    if set(deleted) & set(files):
        raise UpdateError("增量更新清单同时包含新增和删除文件")
    for key in ("from_version", "to_version"):
        if not isinstance(metadata.get(key), str) or parse_version(metadata[key]) is None:
            raise UpdateError("增量更新版本信息无效")
    for path in [*deleted, *files]:
        _validate_update_path(path)
    return metadata


def _validate_update_path(relative: str) -> None:
    if "\\" in relative or ":" in relative:
        raise UpdateError("更新包包含不安全路径")
    path = PurePosixPath(relative)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise UpdateError("更新包包含不安全路径")
    if path.parts[0] in _PROTECTED_ROOTS or relative in _PROTECTED_FILES:
        raise UpdateError("更新清单包含受保护路径")


def _archive_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    files = [member for member in archive.infolist() if not member.is_dir()]
    if not files:
        raise UpdateError("更新压缩包为空")
    if sum(member.file_size for member in files) > MAX_ARCHIVE_BYTES:
        raise UpdateError("更新压缩包解压后超过 500 MB")

    first_parts = {PurePosixPath(member.filename).parts[0] for member in files}
    if len(first_parts) != 1:
        raise UpdateError("更新压缩包目录结构无效")
    wrapper = next(iter(first_parts))
    managed: dict[str, zipfile.ZipInfo] = {}
    for member in files:
        source_path = PurePosixPath(member.filename)
        parts = source_path.parts
        if not parts or parts[0] != wrapper or len(parts) < 2:
            raise UpdateError("更新压缩包目录结构无效")
        relative = PurePosixPath(*parts[1:])
        relative_name = relative.as_posix()
        if "\\" in member.filename or ":" in member.filename:
            raise UpdateError("更新压缩包包含不安全路径")
        if relative.is_absolute() or ".." in relative.parts:
            raise UpdateError("更新压缩包包含不安全路径")
        if member.external_attr >> 16 & 0o170000 == 0o120000:
            raise UpdateError("更新压缩包不能包含符号链接")
        if relative.parts[0] in _PROTECTED_ROOTS or relative.as_posix() in _PROTECTED_FILES:
            continue
        if relative_name == _PATCH_METADATA_PATH:
            continue
        if relative_name in managed:
            raise UpdateError("更新压缩包包含重复路径")
        managed[relative_name] = member

    metadata = _read_patch_metadata(archive)
    if metadata is None and not _REQUIRED_FILES.issubset(managed):
        raise UpdateError("更新压缩包缺少必要程序文件")
    if metadata is not None:
        if set(metadata["files"]) != set(managed):
            raise UpdateError("增量更新文件与清单不一致")
        for relative, member in managed.items():
            digest = hashlib.sha256(archive.read(member)).hexdigest()
            if digest != metadata["files"][relative]:
                raise UpdateError(f"增量更新文件校验失败：{relative}")
    return managed


def validate_archive(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            managed = _archive_members(archive)
            bad_file = archive.testzip()
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError("下载内容不是有效的 ZIP 压缩包") from exc
    if bad_file is not None:
        raise UpdateError(f"更新压缩包已损坏：{bad_file}")
    return sorted(managed)


def _read_archive_version(path: Path) -> Optional[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            files = [member for member in archive.infolist() if not member.is_dir()]
            first_parts = {PurePosixPath(member.filename).parts[0] for member in files}
            if len(first_parts) != 1:
                return None
            wrapper = next(iter(first_parts))
            metadata = json.loads(
                archive.read(f"{wrapper}/.moyomi-version.json").decode("utf-8")
            )
    except (OSError, zipfile.BadZipFile, KeyError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    version = metadata.get("version")
    return version if isinstance(version, str) and parse_version(version) else None


def download_release(
    release: ReleaseInfo,
    *,
    opener: Callable[..., Any] = urllib.request.urlopen,
    root: Path = PROJECT_ROOT,
    progress_callback: Optional[Callable[[DownloadProgress], None]] = None,
    cancel_event: Any = None,
) -> PreparedUpdate:
    def _notify(stage: str, downloaded: int = 0, total: Optional[int] = None, speed_bps: float = 0.0) -> None:
        if progress_callback is not None:
            progress_callback(
                DownloadProgress(stage=stage, downloaded=downloaded, total=total, speed_bps=speed_bps)
            )

    temporary_dir = Path(tempfile.mkdtemp(prefix="moyomi-update-"))
    archive_path = temporary_dir / f"MoYomi-{release.version}.zip"
    ota_failed = False
    try:
        if release.ota_url:
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateCancelledError("已取消下载更新")
            try:
                _validate_download_url(release.ota_url)
                with opener(_request(release.ota_url), timeout=REQUEST_TIMEOUT_SECONDS) as response:
                    final_url = response.geturl() if hasattr(response, "geturl") else release.ota_url
                    _validate_download_url(final_url)
                    archive_bytes = _read_limited(
                        response,
                        MAX_ARCHIVE_BYTES,
                        "增量更新包",
                        stage="downloading_ota",
                        progress_callback=progress_callback,
                        cancel_event=cancel_event,
                    )
                archive_path.write_bytes(archive_bytes)
                _notify("validating", downloaded=len(archive_bytes), total=len(archive_bytes))
                changed_files = validate_archive(archive_path)
                with zipfile.ZipFile(archive_path) as archive:
                    metadata = _read_patch_metadata(archive)
                if metadata is None:
                    raise UpdateError("发布的增量更新包缺少清单")
                if (
                    metadata["from_version"] != APP_VERSION
                    or metadata["to_version"] != release.version
                    or _read_archive_version(archive_path) != release.version
                ):
                    raise UpdateError("增量更新包版本不匹配")
                _validate_incremental_base(metadata, root)
                _notify("launching", downloaded=len(archive_bytes), total=len(archive_bytes))
                return PreparedUpdate(
                    archive_path=archive_path,
                    temporary_dir=temporary_dir,
                    incremental=True,
                    changed_files=len(changed_files),
                )
            except UpdateCancelledError:
                archive_path.unlink(missing_ok=True)
                raise
            except Exception:
                ota_failed = True
                archive_path.unlink(missing_ok=True)

        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("已取消下载更新")
        _validate_download_url(release.full_url)
        full_stage = "downloading_full_fallback" if ota_failed else "downloading_full"
        with opener(_request(release.full_url), timeout=REQUEST_TIMEOUT_SECONDS) as response:
            final_url = response.geturl() if hasattr(response, "geturl") else release.full_url
            _validate_download_url(final_url)
            archive_bytes = _read_limited(
                response,
                MAX_ARCHIVE_BYTES,
                "完整更新包",
                stage=full_stage,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        archive_path.write_bytes(archive_bytes)
        _notify("validating", downloaded=len(archive_bytes), total=len(archive_bytes))
        changed_files = len(validate_archive(archive_path))
        if _read_archive_version(archive_path) != release.version:
            raise UpdateError("完整更新包版本与 Release 标签不匹配")
        _notify("launching", downloaded=len(archive_bytes), total=len(archive_bytes))
        return PreparedUpdate(
            archive_path=archive_path,
            temporary_dir=temporary_dir,
            incremental=False,
            changed_files=changed_files,
        )
    except Exception:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        raise


def _load_state(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def consume_update_result(path: Path = UPDATE_STATE_PATH) -> Optional[dict[str, str]]:
    state = _load_state(path)
    had_legacy_version = state.pop("installed_version", None) is not None
    result = state.pop("last_result", None)
    if not isinstance(result, dict):
        if had_legacy_version:
            _save_state(path, state)
        return None
    _save_state(path, state)
    return {str(key): str(value) for key, value in result.items()}


def _safe_destination(root: Path, relative: str) -> Path:
    destination = (root / Path(relative)).resolve()
    try:
        destination.relative_to(root.resolve())
    except ValueError as exc:
        raise UpdateError("更新文件试图写入程序目录之外") from exc
    return destination


def _validate_incremental_base(metadata: dict[str, Any], root: Path) -> None:
    """Only patch an intact installation of the expected base release."""
    files = metadata.get("base_files")
    if not isinstance(files, dict) or not files:
        raise UpdateError("增量更新包缺少原版本完整性清单，请使用完整更新包")
    if _load_state(root / ".moyomi-version.json").get("version") != metadata["from_version"]:
        raise UpdateError("本地版本与增量更新包不匹配，请使用完整更新包")
    for relative, digest in files.items():
        if not isinstance(relative, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise UpdateError("增量更新原版本完整性清单无效")
        _validate_update_path(relative)
        path = _safe_destination(root, relative)
        try:
            matches = hashlib.sha256(path.read_bytes()).hexdigest() == digest
        except OSError:
            matches = False
        if not matches:
            raise UpdateError(f"本地程序文件缺失或已变更：{relative}，请使用完整更新包")


def _restore_files(root: Path, backup: Path, touched: set[str], existed: set[str]) -> None:
    for relative in touched:
        destination = _safe_destination(root, relative)
        if relative in existed:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup / Path(relative), destination)
        elif destination.is_file():
            destination.unlink()


def _normalize_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def is_private_python_environment(
    python_executable: str = sys.executable,
    root: Path = PROJECT_ROOT,
) -> bool:
    """仅当解释器位于项目专属 .venv/venv 或便携版同级 runtime 目录时返回 True，避免误删系统全局包。"""
    try:
        resolved_python = Path(python_executable).resolve()
        resolved_root = Path(root).resolve()
    except OSError:
        return False
    candidates = (
        resolved_root / ".venv",
        resolved_root / "venv",
        resolved_root.parent / "runtime",
    )
    return any(resolved_python.is_relative_to(folder) for folder in candidates)


def _collect_requirements_files(
    requirements: Path,
    *,
    seen: Optional[set[Path]] = None,
) -> list[Path]:
    """递归收集 requirements.txt 及其通过 -r 引用的本地依赖清单文件。"""
    visited = set() if seen is None else seen
    try:
        resolved = requirements.resolve()
    except OSError:
        return []
    if resolved in visited or not resolved.is_file():
        return []
    visited.add(resolved)
    files = [resolved]
    try:
        lines = resolved.read_text(encoding="utf-8").splitlines()
    except OSError:
        return files
    for raw_line in lines:
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^(?:-r|--requirement)\s+(.+)$", line)
        if not match:
            continue
        ref = (resolved.parent / match.group(1).strip().strip("\"'")).resolve()
        if ref.is_relative_to(resolved.parent):
            files.extend(_collect_requirements_files(ref, seen=visited))
    return files


def _requirements_snapshot(root: Path) -> dict[str, bytes]:
    """读取 requirements.txt 及其关联清单的字节内容，避免只改 requirements-common.txt 时漏装依赖。"""
    entry = root / "requirements.txt"
    if not entry.is_file():
        return {}
    resolved_root = root.resolve()
    snapshot: dict[str, bytes] = {}
    for file_path in _collect_requirements_files(entry):
        try:
            key = file_path.relative_to(resolved_root).as_posix()
            snapshot[key] = file_path.read_bytes()
        except (OSError, ValueError):
            continue
    return snapshot


def _requirement_applies(spec: str) -> tuple[Optional[str], bool]:
    """解析单条 PEP 508 依赖声明，返回 (规范化包名, 是否适用于当前环境)。"""
    try:
        from packaging.requirements import InvalidRequirement, Requirement

        req = Requirement(spec)
        applies = True if req.marker is None else bool(req.marker.evaluate())
        return _normalize_package_name(req.name), applies
    except ImportError:
        pass
    except Exception:
        return None, False

    body, _, marker = spec.partition(";")
    if marker and "extra ==" in marker.replace(" ", ""):
        return None, False
    match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", body.strip())
    if not match:
        return None, False
    return _normalize_package_name(match.group(1)), True


def _parse_requirements_specs(requirements: Path) -> dict[str, str]:
    """解析依赖清单中的全部有效直接依赖，返回 {规范化包名: 去掉注释后的原始声明}。"""
    specs: dict[str, str] = {}
    for file_path in _collect_requirements_files(requirements):
        try:
            lines = file_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for raw_line in lines:
            line = raw_line.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            name, applies = _requirement_applies(line)
            if name and applies:
                specs[name] = line
    return specs


def _directory_size(folder: Path) -> int:
    total = 0
    try:
        for item in folder.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _distribution_size(dist: Any) -> int:
    total = 0
    files = getattr(dist, "files", None) or ()
    for rel in files:
        try:
            path = Path(dist.locate_file(rel))
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def find_legacy_ocr_model_dirs(root: Path = PROJECT_ROOT) -> list[Path]:
    """返回 models/ 目录下残留的旧版 PaddleOCR 模型文件夹。"""
    models_dir = Path(root) / "models"
    return [
        models_dir / name
        for name in _LEGACY_OCR_MODEL_DIRS
        if (models_dir / name).is_dir()
    ]


def find_redundant_dependencies(
    root: Path = PROJECT_ROOT,
    *,
    python_executable: str = sys.executable,
    distributions: Optional[Iterable[Any]] = None,
) -> RedundantDependencies:
    """对比当前依赖清单与私有 Python 环境已安装包，找出不再被使用的冗余孤儿包与旧模型目录。"""
    resolved_root = Path(root).resolve()
    requirements = resolved_root / "requirements.txt"
    if not requirements.is_file():
        return RedundantDependencies()
    if distributions is None and not is_private_python_environment(python_executable, resolved_root):
        return RedundantDependencies()

    specs = _parse_requirements_specs(requirements)
    if not specs:
        return RedundantDependencies()

    if distributions is None:
        importlib.invalidate_caches()
        distributions = importlib.metadata.distributions()

    installed: dict[str, Any] = {}
    for dist in distributions:
        raw_name = None
        metadata = getattr(dist, "metadata", None)
        if metadata is not None:
            raw_name = metadata.get("Name") if hasattr(metadata, "get") else metadata["Name"]
        if not raw_name:
            raw_name = getattr(dist, "name", None)
        if raw_name:
            installed[_normalize_package_name(str(raw_name))] = dist

    keep: set[str] = set()
    pending = deque(set(specs) | set(_BASE_PYTHON_PACKAGES))
    while pending:
        current = pending.popleft()
        if current in keep or current not in installed:
            continue
        keep.add(current)
        for req_text in getattr(installed[current], "requires", None) or ():
            dep_name, applies = _requirement_applies(req_text)
            if dep_name and applies and dep_name in installed and dep_name not in keep:
                pending.append(dep_name)

    orphans = sorted(set(installed) - keep)
    legacy_dirs = find_legacy_ocr_model_dirs(resolved_root)
    estimated = sum(_distribution_size(installed[name]) for name in orphans)
    estimated += sum(_directory_size(folder) for folder in legacy_dirs)
    return RedundantDependencies(
        packages=tuple(orphans),
        model_dirs=tuple(folder.name for folder in legacy_dirs),
        estimated_bytes=estimated,
    )


def format_size_mb(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "0 MB"
    mb = size_bytes / (1024 * 1024)
    return f"{mb:.1f} MB" if mb < 10 else f"{mb:.0f} MB"


def _clear_readonly(path: Path) -> None:
    """清除 Windows 只读属性，避免从压缩包解压出的扩展模块在卸载时触发 WinError 5。"""
    try:
        if path.is_dir():
            for item in path.rglob("*"):
                try:
                    os.chmod(item, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    continue
        if path.exists():
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _is_file_writable_exclusively(path: Path) -> bool:
    """通过同目录原地重命名探测文件是否被其他进程占用（不会修改文件内容）。"""
    if not path.is_file():
        return True
    _clear_readonly(path)
    probe = path.with_name(f".{path.name}.moyomi-probe-{os.getpid()}")
    try:
        path.rename(probe)
        probe.rename(path)
        return True
    except OSError:
        if probe.is_file() and not path.is_file():
            try:
                probe.rename(path)
            except OSError:
                pass
        return False


def _wait_until_file_unlocked(path: Path, *, timeout: float = 8.0, interval: float = 0.25) -> bool:
    """等待刚退出的旧进程或杀毒软件释放 DLL 句柄；超时仍被占用则返回 False。"""
    deadline = time.monotonic() + timeout
    while True:
        if _is_file_writable_exclusively(path):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def _find_cv2_pyd_path(python_executable: str, root: Path) -> Optional[Path]:
    """定位当前私有环境中的 cv2.pyd，用于卸载旧 OpenCV 前的锁预检。"""
    py_path = Path(python_executable).resolve()
    candidates = (
        py_path.parent / "Lib" / "site-packages" / "cv2" / "cv2.pyd",
        py_path.parent.parent / "Lib" / "site-packages" / "cv2" / "cv2.pyd",
        Path(root).resolve() / ".venv" / "Lib" / "site-packages" / "cv2" / "cv2.pyd",
        Path(root).resolve().parent / "runtime" / "Lib" / "site-packages" / "cv2" / "cv2.pyd",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _same_drive_pip_env(root: Path) -> tuple[dict[str, str], Optional[Path]]:
    """在程序同盘创建临时目录给 pip 使用，避免跨盘 shutil.move 退化为复制+删除并放大文件锁。"""
    env = os.environ.copy()
    try:
        temp_dir = Path(tempfile.mkdtemp(prefix=".moyomi-pip-tmp-", dir=str(root)))
        env["TEMP"] = str(temp_dir)
        env["TMP"] = str(temp_dir)
        return env, temp_dir
    except OSError:
        return env, None


def _format_pip_error(raw: str, prefix: str) -> str:
    text = (raw or "").strip()
    if "WinError 5" in text or "PermissionError" in text or "拒绝访问" in text:
        match = re.search(r"PermissionError:[^\r\n]+", text)
        detail = match.group(0).strip() if match else "文件被其他程序占用或无写入权限"
        return (
            f"{prefix}：{detail}。"
            "请先关闭所有 MoYomi 窗口（含任务管理器中残留的 python.exe）并避开杀毒软件扫描后重试。"
        )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tail = "\n".join(lines[-4:]) if lines else "pip 执行失败"
    return f"{prefix}：{tail[-400:]}"


def _prune_redundant_dependencies(
    python_executable: str,
    root: Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    finder: Callable[..., RedundantDependencies] = find_redundant_dependencies,
    unlock_waiter: Callable[[Path], bool] = _wait_until_file_unlocked,
) -> RedundantDependencies:
    """在私有环境中分两阶段卸载冗余包：先清非 OpenCV 大头包，再在确认无占用后清理冲突 OpenCV。"""
    resolved_root = Path(root).resolve()
    if not is_private_python_environment(python_executable, resolved_root):
        return RedundantDependencies()

    redundant = finder(resolved_root, python_executable=python_executable)
    if not redundant.has_items:
        return redundant

    opencv_packages = tuple(pkg for pkg in redundant.packages if pkg in _OPENCV_CONFLICT_PACKAGES)
    regular_packages = tuple(pkg for pkg in redundant.packages if pkg not in _OPENCV_CONFLICT_PACKAGES)
    removed_packages: list[str] = []
    removed_model_dirs: list[str] = []
    skipped_opencv = False

    pip_env, pip_temp_dir = _same_drive_pip_env(resolved_root)
    try:
        # 阶段 1：先卸载普通冗余包（Paddle / SciPy 等大头），避免因 cv2.pyd 被占用导致全部清理中止。
        if regular_packages:
            uninstall = runner(
                [python_executable, "-m", "pip", "uninstall", "-y", *regular_packages],
                cwd=str(resolved_root),
                env=pip_env,
                capture_output=True,
                text=True,
                timeout=600,
            )
            if uninstall.returncode != 0:
                raise UpdateError(
                    _format_pip_error(uninstall.stderr or uninstall.stdout, "清理旧版依赖失败")
                )
            removed_packages.extend(regular_packages)

        # 删除旧 PaddleOCR 模型目录（无进程占用）。
        for dir_name in redundant.model_dirs:
            target = resolved_root / "models" / dir_name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            if not target.exists():
                removed_model_dirs.append(dir_name)

        # 阶段 2：单独处理冲突的 OpenCV 包，卸载前先确认 cv2.pyd 已解除占用，防止半途失败破坏 cv2 目录。
        if opencv_packages:
            cv2_pyd = _find_cv2_pyd_path(python_executable, resolved_root)
            if cv2_pyd is not None:
                _clear_readonly(cv2_pyd.parent)
            if cv2_pyd is not None and not unlock_waiter(cv2_pyd):
                skipped_opencv = True
            else:
                uninstall_cv = runner(
                    [python_executable, "-m", "pip", "uninstall", "-y", *opencv_packages],
                    cwd=str(resolved_root),
                    env=pip_env,
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
                if uninstall_cv.returncode != 0:
                    raise UpdateError(
                        _format_pip_error(
                            uninstall_cv.stderr or uninstall_cv.stdout,
                            "清理旧版 OpenCV 失败",
                        )
                    )
                removed_packages.extend(opencv_packages)

                # 卸载旧 opencv-python / opencv-contrib-python 会一并删掉共用 cv2 加载脚本，需重装 headless 恢复。
                specs = _parse_requirements_specs(resolved_root / "requirements.txt")
                headless_spec = specs.get("opencv-python-headless")
                if headless_spec:
                    reinstall = runner(
                        [
                            python_executable,
                            "-m",
                            "pip",
                            "install",
                            "--force-reinstall",
                            "--no-deps",
                            headless_spec,
                        ],
                        cwd=str(resolved_root),
                        env=pip_env,
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                    if reinstall.returncode != 0:
                        raise UpdateError(
                            _format_pip_error(
                                reinstall.stderr or reinstall.stdout,
                                "恢复 opencv-python-headless 失败",
                            )
                        )
    finally:
        if pip_temp_dir is not None:
            shutil.rmtree(pip_temp_dir, ignore_errors=True)

    if skipped_opencv:
        progress = []
        if removed_packages:
            progress.append(f"已先清理 {len(removed_packages)} 个其他旧依赖")
        if removed_model_dirs:
            progress.append(f"{len(removed_model_dirs)} 个旧模型目录")
        prefix = ("，".join(progress) + "；但") if progress else ""
        raise UpdateError(
            f"{prefix}cv2.pyd 仍被其他进程占用（已跳过卸载以免损坏 OpenCV）。"
            "请先关闭所有 MoYomi 窗口（含任务管理器中残留的 python.exe）后再点一次「清理冗余依赖」。"
        )

    return RedundantDependencies(
        packages=tuple(removed_packages),
        model_dirs=tuple(removed_model_dirs),
        estimated_bytes=redundant.estimated_bytes,
    )


def _install_requirements(python_executable: str, requirements: Path) -> None:
    cv2_pyd = _find_cv2_pyd_path(python_executable, requirements.parent)
    if cv2_pyd is not None:
        _clear_readonly(cv2_pyd.parent)
    pip_env, pip_temp_dir = _same_drive_pip_env(requirements.parent)
    try:
        result = subprocess.run(
            [python_executable, "-m", "pip", "install", "-r", str(requirements)],
            cwd=str(requirements.parent),
            env=pip_env,
            capture_output=True,
            text=True,
            timeout=1800,
        )
    finally:
        if pip_temp_dir is not None:
            shutil.rmtree(pip_temp_dir, ignore_errors=True)
    if result.returncode != 0:
        raise UpdateError(_format_pip_error(result.stderr or result.stdout, "依赖更新失败"))
    # 依赖安装完成后，若当前是项目专属环境，顺带清理不再需要的旧版孤儿依赖；清理失败不阻断已成功的更新。
    try:
        _prune_redundant_dependencies(python_executable, requirements.parent)
    except Exception:
        pass


def _creation_flags() -> int:
    if os.name != "nt":
        return 0
    return subprocess.CREATE_NO_WINDOW


def apply_update(
    archive_path: Path,
    root: Path,
    python_executable: str,
    target_version: str,
    *,
    restart: bool = True,
    requirements_installer: Callable[[str, Path], None] = _install_requirements,
) -> bool:
    """Apply a prepared archive. This function is run by the detached helper."""
    root = root.resolve()
    state_path = root / "config" / "update_state.json"
    state = _load_state(state_path)
    state.pop("installed_version", None)
    original_state = state.copy()
    old_managed = {
        str(item)
        for item in state.get("managed_files", [])
        if isinstance(item, str)
    }
    backup = archive_path.parent / "backup"
    stage = archive_path.parent / "stage"
    shutil.rmtree(backup, ignore_errors=True)
    shutil.rmtree(stage, ignore_errors=True)
    backup.mkdir(parents=True)
    stage.mkdir(parents=True)

    try:
        with zipfile.ZipFile(archive_path) as archive:
            metadata = _read_patch_metadata(archive)
            members = _archive_members(archive)
            if _read_archive_version(archive_path) != target_version:
                raise UpdateError("更新包版本与目标版本不匹配")
            if metadata is not None and metadata["to_version"] != target_version:
                raise UpdateError("增量更新包版本与目标版本不匹配")
            if metadata is not None:
                _validate_incremental_base(metadata, root)
            deleted_files = set(metadata["deleted"]) if metadata is not None else set()
            if metadata is None:
                new_managed = set(members)
                touched = new_managed | (old_managed - new_managed)
            else:
                new_managed = (old_managed | set(members)) - deleted_files
                touched = set(members) | deleted_files
            for relative, member in members.items():
                destination = _safe_destination(stage, relative)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)

        existed: set[str] = set()
        for relative in touched:
            destination = _safe_destination(root, relative)
            if destination.is_file():
                existed.add(relative)
                backup_file = backup / Path(relative)
                backup_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, backup_file)

        old_requirements = _requirements_snapshot(root)

        try:
            files_to_delete = deleted_files if metadata is not None else old_managed - new_managed
            for relative in files_to_delete:
                destination = _safe_destination(root, relative)
                if destination.is_file():
                    destination.unlink()
            for relative in members:
                source = stage / Path(relative)
                destination = _safe_destination(root, relative)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            new_requirements = _requirements_snapshot(root)
            if old_requirements != new_requirements:
                requirements_installer(python_executable, root / "requirements.txt")
            state["managed_files"] = sorted(new_managed)
            state["last_result"] = {
                "status": "success",
                "version": target_version,
                "message": f"已成功更新到 {target_version}",
            }
            _save_state(state_path, state)
        except Exception:
            _restore_files(root, backup, touched, existed)
            state = original_state
            raise

        success = True
    except Exception as exc:
        state["last_result"] = {
            "status": "error",
            "version": target_version,
            "message": str(exc),
        }
        _save_state(state_path, state)
        success = False

    if restart:
        subprocess.Popen(
            [python_executable, str(root / "ui.py")],
            cwd=str(root),
            creationflags=_creation_flags(),
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return success


def _wait_for_process(process_id: int, timeout: float = 30.0) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        synchronize = 0x00100000
        wait_timeout = 0x00000102
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(synchronize, False, process_id)
        if not handle:
            return
        try:
            result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        finally:
            kernel32.CloseHandle(handle)
        if result == wait_timeout:
            raise UpdateError("等待旧程序退出超时")
        return

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(process_id, 0)
        except OSError:
            return
        time.sleep(0.2)
    raise UpdateError("等待旧程序退出超时")


def launch_installer(
    prepared: PreparedUpdate,
    release: ReleaseInfo,
    *,
    root: Path = PROJECT_ROOT,
    python_executable: str = sys.executable,
    process_id: int = os.getpid(),
) -> None:
    helper = prepared.temporary_dir / "moyomi_update_helper.py"
    shutil.copy2(Path(__file__), helper)
    subprocess.Popen(
        [
            python_executable,
            str(helper),
            "--apply",
            str(prepared.archive_path),
            str(root),
            python_executable,
            release.version,
            str(process_id),
        ],
        cwd=str(prepared.temporary_dir.parent),
        creationflags=_creation_flags(),
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def apply_dependency_cleanup(
    root: Path,
    python_executable: str,
    *,
    restart: bool = True,
    pruner: Callable[[str, Path], RedundantDependencies] = _prune_redundant_dependencies,
) -> bool:
    """在独立进程中清理私有环境的冗余旧依赖与旧 OCR 模型目录，并重启界面。"""
    resolved_root = Path(root).resolve()
    current_version = _installed_version_at(resolved_root)
    state_path = resolved_root / "config" / "update_state.json"
    state = _load_state(state_path)
    try:
        cleaned = pruner(python_executable, resolved_root)
        parts = []
        if cleaned.packages:
            parts.append(f"{len(cleaned.packages)} 个旧版冗余依赖")
        if cleaned.model_dirs:
            parts.append(f"{len(cleaned.model_dirs)} 个旧模型目录")
        if parts:
            size_hint = (
                f"，释放约 {format_size_mb(cleaned.estimated_bytes)}"
                if cleaned.estimated_bytes > 0
                else ""
            )
            message = f"已清理{'和'.join(parts)}{size_hint}"
        else:
            message = "当前环境没有需要清理的旧版冗余依赖"
        state["last_result"] = {
            "status": "success",
            "version": current_version,
            "message": message,
        }
        _save_state(state_path, state)
        success = True
    except Exception as exc:
        state["last_result"] = {
            "status": "error",
            "version": current_version,
            "message": str(exc),
        }
        _save_state(state_path, state)
        success = False

    if restart:
        subprocess.Popen(
            [python_executable, str(resolved_root / "ui.py")],
            cwd=str(resolved_root),
            creationflags=_creation_flags(),
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return success


def launch_dependency_cleanup(
    *,
    root: Path = PROJECT_ROOT,
    python_executable: str = sys.executable,
    process_id: int = os.getpid(),
) -> Path:
    """复制独立清理脚本并在主程序退出后执行，规避 Windows 下 cv2.pyd 文件锁。"""
    if not is_private_python_environment(python_executable, root):
        raise UpdateError("当前未使用项目专属虚拟环境，已跳过清理以防误删系统全局依赖")
    temporary_dir = Path(tempfile.mkdtemp(prefix="moyomi-cleanup-"))
    helper = temporary_dir / "moyomi_cleanup_helper.py"
    shutil.copy2(Path(__file__), helper)
    subprocess.Popen(
        [
            python_executable,
            str(helper),
            "--cleanup",
            str(Path(root).resolve()),
            python_executable,
            str(process_id),
        ],
        cwd=str(temporary_dir.parent),
        creationflags=_creation_flags(),
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return temporary_dir


def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        nargs=5,
        metavar=("ARCHIVE", "ROOT", "PYTHON", "VERSION", "PARENT_PID"),
    )
    parser.add_argument(
        "--cleanup",
        nargs=3,
        metavar=("ROOT", "PYTHON", "PARENT_PID"),
    )
    args = parser.parse_args()
    if args.cleanup:
        root, python_executable, parent_pid = args.cleanup
        try:
            _wait_for_process(int(parent_pid))
            # 给 Windows 与杀毒软件短暂缓冲，等待旧进程完全释放已映射的 .pyd / .dll 句柄。
            time.sleep(0.5)
            success = apply_dependency_cleanup(Path(root), python_executable)
            shutil.rmtree(Path(__file__).resolve().parent, ignore_errors=True)
            return 0 if success else 1
        except Exception as exc:
            state_path = Path(root) / "config" / "update_state.json"
            state = _load_state(state_path)
            state["last_result"] = {
                "status": "error",
                "version": _installed_version_at(Path(root)),
                "message": str(exc),
            }
            _save_state(state_path, state)
            subprocess.Popen(
                [python_executable, str(Path(root) / "ui.py")],
                cwd=str(root),
                creationflags=_creation_flags(),
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return 1
    if not args.apply:
        return 0
    archive, root, python_executable, version, parent_pid = args.apply
    try:
        _wait_for_process(int(parent_pid))
        time.sleep(0.5)
        success = apply_update(
            Path(archive),
            Path(root),
            python_executable,
            version,
        )
        shutil.rmtree(Path(archive).parent, ignore_errors=True)
        return 0 if success else 1
    except Exception as exc:
        state_path = Path(root) / "config" / "update_state.json"
        state = _load_state(state_path)
        state.pop("installed_version", None)
        state["last_result"] = {
            "status": "error",
            "version": version,
            "message": str(exc),
        }
        _save_state(state_path, state)
        subprocess.Popen(
            [python_executable, str(Path(root) / "ui.py")],
            cwd=str(root),
            creationflags=_creation_flags(),
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(_main())
