"""Consent-driven releases updater for the Windows onefile desktop EXE.

No credentials, no vehicle access, and no in-process replacement. SHA-256
checks integrity against assets in the same pinned GitHub repo; it is not a
code-signing or publisher-authentication mechanism.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

from builder_workflow import _firmware_or_card, _is_removable

# Fork CalVer (YY.M.N), independent of the upstream source version.
__version__ = "27.1.4"
UPSTREAM_BASE = "emrdole-kr v1.2.3"
REPOSITORY = "nu4ddi4/genesis-dh-g80-gcs-aa"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
LATEST_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
EXE_NAME = "GenesisDH_Builder.exe"
SUMS_NAME = "SHA256SUMS.txt"
MIN_EXE_BYTES = 1024 * 1024
MAX_EXE_BYTES = 150 * 1024 * 1024
MAX_SUMS_BYTES = 64 * 1024
MAX_API_BYTES = 2 * 1024 * 1024
CHUNK_SIZE = 256 * 1024
REQUEST_TIMEOUT = 10
TOTAL_TIMEOUT = 180
HEX_256 = re.compile(r"[0-9a-fA-F]{64}")
_STABLE_VERSION = re.compile(
    r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
_ASSET_HOSTS = frozenset({
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
})


class UpdateError(RuntimeError):
    """A safe-to-display failure; the current executable is untouched."""


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    notes: str
    release_url: str
    exe_url: str
    exe_size: int
    sums_url: str
    sums_size: int


@dataclass(frozen=True)
class PreparedUpdate:
    target_path: Path
    staged_path: Path
    old_sha256: str
    new_sha256: str
    new_size: int


def stable_version(value: str) -> tuple[int, int, int]:
    """Parse stable SemVer with optional v prefix/build metadata; reject pre-releases."""
    if not isinstance(value, str) or len(value) > 128:
        raise ValueError("올바르지 않은 버전")
    match = _STABLE_VERSION.fullmatch(value)
    if not match:
        raise ValueError("정식 버전 태그가 아닙니다.")
    return tuple(int(part) for part in match.groups())


def _safe_https(url: str) -> tuple[str, str]:
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise UpdateError("잘못된 HTTPS 주소입니다.") from exc
    if (
        parts.scheme != "https" or not parts.hostname
        or parts.netloc != parts.hostname or parts.fragment
    ):
        raise UpdateError("허용되지 않는 HTTPS 주소입니다.")
    return parts.hostname, unquote(parts.path)


def _asset_url(tag: str, name: str) -> str:
    return f"{RELEASES_URL}/download/{quote(tag, safe='')}/{name}"


def _verified_api_asset_url(url: object, tag: str, name: str) -> str:
    if not isinstance(url, str):
        raise UpdateError("다운로드 주소가 없습니다.")
    host, path = _safe_https(url)
    if (
        host != "github.com"
        or path != f"/{REPOSITORY}/releases/download/{tag}/{name}"
        or urlsplit(url).query
    ):
        raise UpdateError("공식 릴리스 파일 주소와 일치하지 않습니다.")
    # Construct a canonical URL instead of trusting arbitrary API text.
    return _asset_url(tag, name)


class _PinnedRedirect(HTTPRedirectHandler):
    """Only GitHub's official release CDN hosts may receive asset redirects."""
    def __init__(self, original_url: str):
        self.host, self.path = _safe_https(original_url)
        super().__init__()

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host, path = _safe_https(newurl)
        if self.host == "api.github.com":
            permitted = host == self.host and path == self.path
        else:
            permitted = host in _ASSET_HOSTS or (host == self.host and path == self.path)
        if not permitted:
            raise UpdateError("허용되지 않는 다운로드 리디렉션입니다.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https(url: str):
    host, path = _safe_https(url)
    if not (
        (host == "api.github.com" and path == urlsplit(LATEST_API).path)
        or (host == "github.com" and path.startswith(f"/{REPOSITORY}/releases/download/"))
    ):
        raise UpdateError("공식 GitHub 주소가 아닙니다.")
    request = Request(url, headers={
        "User-Agent": f"GenesisDH-Builder/{__version__}",
        "Accept": "application/vnd.github+json" if host == "api.github.com" else "application/octet-stream",
        "Accept-Encoding": "identity",
    })
    return build_opener(_PinnedRedirect(url)).open(request, timeout=REQUEST_TIMEOUT)


def _declared_size(response) -> int | None:
    header = response.headers.get("Content-Length")
    if header is None:
        return None
    try:
        size = int(header)
    except (ValueError, TypeError) as exc:
        raise UpdateError("서버 파일 크기 정보가 올바르지 않습니다.") from exc
    if size < 0:
        raise UpdateError("서버 파일 크기 정보가 올바르지 않습니다.")
    return size


def _chunks(response, maximum: int, expected: int | None = None):
    declared = _declared_size(response)
    if declared is not None and (declared > maximum or (expected is not None and declared != expected)):
        raise UpdateError("다운로드 파일 크기가 맞지 않습니다.")
    count = 0
    deadline = time.monotonic() + TOTAL_TIMEOUT
    while True:
        if time.monotonic() > deadline:
            raise UpdateError("다운로드 시간이 너무 오래 걸립니다.")
        block = response.read(min(CHUNK_SIZE, maximum - count + 1))
        if not block:
            break
        count += len(block)
        if count > maximum or (expected is not None and count > expected):
            raise UpdateError("다운로드 파일 크기가 제한을 초과했습니다.")
        yield block
    if (expected is not None and count != expected) or (declared is not None and count != declared):
        raise UpdateError("다운로드 파일이 잘렸거나 크기가 맞지 않습니다.")


def _read_bytes(url: str, maximum: int, expected: int | None = None) -> bytes:
    try:
        with _open_https(url) as response:
            return b"".join(_chunks(response, maximum, expected))
    except UpdateError:
        raise
    except (OSError, URLError, ValueError, http.client.HTTPException) as exc:
        raise UpdateError("GitHub 연결 또는 다운로드에 실패했습니다.") from exc


def _release_from_json(data: object, current_version: str) -> ReleaseInfo | None:
    if not isinstance(data, dict):
        raise UpdateError("릴리스 정보를 읽을 수 없습니다.")
    if data.get("draft") is not False or data.get("prerelease") is not False:
        return None
    tag = data.get("tag_name")
    try:
        latest = stable_version(tag)
    except ValueError:
        return None
    try:
        current = stable_version(current_version)
    except ValueError as exc:
        raise UpdateError("현재 프로그램 버전이 올바르지 않습니다.") from exc
    if latest <= current:
        return None

    def asset(name: str, minimum: int, maximum: int) -> tuple[str, int]:
        assets = data.get("assets")
        if not isinstance(assets, list):
            raise UpdateError("릴리스 다운로드 파일 목록이 없습니다.")
        matches = [item for item in assets if isinstance(item, dict) and item.get("name") == name]
        if len(matches) != 1:
            raise UpdateError(f"릴리스에 {name} 파일이 하나만 있어야 합니다.")
        item = matches[0]
        size = item.get("size")
        if type(size) is not int or not minimum <= size <= maximum:
            raise UpdateError(f"{name} 파일 크기가 비정상입니다.")
        if item.get("state", "uploaded") != "uploaded":
            raise UpdateError(f"{name} 업로드가 완료되지 않았습니다.")
        return _verified_api_asset_url(item.get("browser_download_url"), tag, name), size

    exe_url, exe_size = asset(EXE_NAME, MIN_EXE_BYTES, MAX_EXE_BYTES)
    sums_url, sums_size = asset(SUMS_NAME, 1, MAX_SUMS_BYTES)
    body = data.get("body")
    notes = body.strip()[:3000] if isinstance(body, str) else ""
    return ReleaseInfo(".".join(map(str, latest)), tag, notes or "변경 요약 없음",
                       f"{RELEASES_URL}/tag/{quote(tag, safe='')}",
                       exe_url, exe_size, sums_url, sums_size)


def check_for_update(current_version: str = __version__) -> ReleaseInfo | None:
    try:
        data = json.loads(_read_bytes(LATEST_API, MAX_API_BYTES))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise UpdateError("GitHub 릴리스 응답을 읽을 수 없습니다.") from exc
    return _release_from_json(data, current_version)


def quiet_check_for_update(current_version: str = __version__) -> ReleaseInfo | None:
    try:
        return check_for_update(current_version)
    except UpdateError:
        return None


def _manifest_hash(raw: bytes) -> str:
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeError as exc:
        raise UpdateError("SHA256SUMS 파일 인코딩이 올바르지 않습니다.") from exc
    matches = []
    for line in lines:
        if not line.strip():
            continue
        # Standard SHA256SUMS syntax (two spaces or space+asterisk).
        match = re.fullmatch(r"([0-9A-Fa-f]{64}) [ *]([^\r\n]+)", line)
        if not match:
            raise UpdateError("SHA256SUMS의 형식이 올바르지 않습니다.")
        digest, filename = match.groups()
        if filename.casefold() == EXE_NAME.casefold():
            if filename != EXE_NAME:
                raise UpdateError("SHA256SUMS 파일 이름이 정확하지 않습니다.")
            matches.append(digest.lower())
    if len(matches) != 1:
        raise UpdateError("SHA256SUMS에 EXE 체크섬이 하나만 있어야 합니다.")
    return matches[0]


def _sha256_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _download_verified_exe(release: ReleaseInfo, staging: Path, digest: str) -> None:
    """Create only our unique staging file, remove it on every failed check."""
    if not HEX_256.fullmatch(digest) or not MIN_EXE_BYTES <= release.exe_size <= MAX_EXE_BYTES:
        raise UpdateError("EXE 크기 또는 체크섬이 비정상입니다.")
    created = False
    verified = False
    try:
        with staging.open("xb") as destination:
            created = True
            sha = hashlib.sha256()
            magic = b""
            with _open_https(release.exe_url) as response:
                for block in _chunks(response, MAX_EXE_BYTES, release.exe_size):
                    magic = (magic + block[:2])[:2]
                    sha.update(block)
                    destination.write(block)
            destination.flush()
            os.fsync(destination.fileno())
        if magic != b"MZ" or sha.hexdigest() != digest.lower():
            raise UpdateError("새 EXE 무결성 검사 실패 (SHA-256 또는 파일 형식).")
        if staging.stat().st_size != release.exe_size or _sha256_file(staging) != digest.lower():
            raise UpdateError("저장된 EXE 무결성 검사 실패.")
        verified = True
    except UpdateError:
        raise
    except (OSError, URLError, ValueError, http.client.HTTPException) as exc:
        raise UpdateError("새 EXE 다운로드 또는 저장 실패.") from exc
    finally:
        if created and not verified:
            try:
                staging.unlink()
            except OSError as exc:
                raise UpdateError(f"손상된 임시 파일을 제거하지 못했습니다. 실행하지 마세요: {staging}") from exc


def can_auto_update() -> bool:
    return os.name == "nt" and bool(getattr(sys, "frozen", False)) and Path(sys.executable).name == EXE_NAME


def _current_target() -> Path:
    if not can_auto_update():
        raise UpdateError("Windows EXE 실행에서만 자동 교체를 지원합니다.")
    try:
        target = Path(sys.executable).resolve(strict=True)
        if target.name != EXE_NAME or not _regular(Path(sys.executable)):
            raise OSError("EXE missing")
        if not _is_fixed_drive(target.parent) or _is_removable(target.parent) or any(
            _firmware_or_card(folder) for folder in (target.parent, *target.parent.parents)
        ):
            raise UpdateError("SD, 네트워크 드라이브, 펌웨어 또는 설치 패키지 폴더에서는 EXE 자동 교체를 지원하지 않습니다. PC의 고정 드라이브에서 실행하세요.")
        return target
    except OSError as exc:
        raise UpdateError("현재 EXE 경로를 확인하지 못했습니다.") from exc


def _validate_release_info(release: ReleaseInfo) -> None:
    """Recheck trust boundary when starting a user-approved download."""
    try:
        if stable_version(release.tag) <= stable_version(__version__):
            raise UpdateError("최신 정식 버전만 다운로드할 수 있습니다.")
    except ValueError as exc:
        raise UpdateError("정식 릴리스 태그가 아닙니다.") from exc
    if (
        release.exe_url != _verified_api_asset_url(release.exe_url, release.tag, EXE_NAME)
        or release.sums_url != _verified_api_asset_url(release.sums_url, release.tag, SUMS_NAME)
        or not MIN_EXE_BYTES <= release.exe_size <= MAX_EXE_BYTES
        or not 1 <= release.sums_size <= MAX_SUMS_BYTES
    ):
        raise UpdateError("릴리스 파일 정보가 올바르지 않습니다.")


def prepare_update(release: ReleaseInfo) -> PreparedUpdate:
    """Download only after UI consent. Never modifies the running EXE."""
    target = _current_target()
    _validate_release_info(release)
    try:
        # Staged, helper and replacement copies plus space for rollback.
        if shutil.disk_usage(target.parent).free < 3 * release.exe_size + 3 * target.stat().st_size + 1024 * 1024:
            raise UpdateError("업데이트 및 백업을 위한 디스크 공간이 부족합니다.")
        old_hash = _sha256_file(target)
    except OSError as exc:
        raise UpdateError("기존 EXE를 확인하거나 디스크 공간을 검사할 수 없습니다.") from exc
    digest = _manifest_hash(_read_bytes(release.sums_url, MAX_SUMS_BYTES, release.sums_size))
    staged = target.parent / f".GenesisDH-update-{uuid.uuid4().hex}.pending"
    _download_verified_exe(release, staged, digest)
    return PreparedUpdate(target, staged, old_hash, digest, release.exe_size)


def discard_prepared_update(prepared: PreparedUpdate) -> None:
    """Discard our staged file, not the current EXE. Only before helper launch."""
    path = prepared.staged_path
    if path.parent != prepared.target_path.parent or not re.fullmatch(r"\.GenesisDH-update-[0-9a-f]{32}\.pending", path.name):
        raise UpdateError("알 수 없는 임시 파일은 삭제하지 않습니다.")
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise UpdateError(f"임시 파일을 삭제하지 못했습니다: {path}") from exc


def _check_prepared(prepared: PreparedUpdate) -> None:
    target = _current_target()
    try:
        if (
            target != prepared.target_path
            or prepared.staged_path.parent != target.parent
            or not re.fullmatch(r"\.GenesisDH-update-[0-9a-f]{32}\.pending", prepared.staged_path.name)
            or not HEX_256.fullmatch(prepared.old_sha256)
            or not HEX_256.fullmatch(prepared.new_sha256)
            or not MIN_EXE_BYTES <= prepared.new_size <= MAX_EXE_BYTES
            or not _regular(prepared.staged_path)
            or prepared.staged_path.stat().st_size != prepared.new_size
            or _sha256_file(prepared.staged_path) != prepared.new_sha256
            or _sha256_file(target) != prepared.old_sha256
        ):
            raise UpdateError("기존 EXE 또는 검증한 파일이 변경되었습니다.")
    except OSError as exc:
        raise UpdateError("교체 전 파일 확인에 실패했습니다.") from exc



# The downloaded executable is copied to a distinct helper image. The helper
# never replaces itself or the verified staged file; all paths are derived
# from one token and the running helper's directory.
_TOKEN = re.compile(r"[0-9a-f]{32}")
_PENDING = re.compile(r"\.GenesisDH-update-[0-9a-f]{32}\.pending")
_RETRY_COUNT = 40
_RETRY_SECONDS = 0.25
_PARENT_WAIT_MS = 120_000


def _regular(path: Path) -> bool:
    import stat
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _matches(path: Path, digest: str, size: int | None = None) -> bool:
    try:
        return _regular(path) and (size is None or path.stat().st_size == size) and _sha256_file(path) == digest
    except OSError:
        return False


def _copy_exclusive(source: Path, destination: Path) -> None:
    with source.open("rb") as inp, destination.open("xb") as out:
        shutil.copyfileobj(inp, out, CHUNK_SIZE)
        out.flush()
        os.fsync(out.fileno())


def _write_exclusive(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())


def _marker(path: Path, token: str, kind: str) -> bool:
    try:
        return _regular(path) and path.stat().st_size <= 80 and path.read_text(encoding="ascii") == f"{kind}:{token}"
    except (OSError, UnicodeError):
        return False


@dataclass(frozen=True)
class _Handoff:
    folder: Path
    token: str

    def path(self, suffix: str) -> Path:
        return self.folder / f".GenesisDH-update-{self.token}{suffix}"

    @property
    def target(self) -> Path:
        return self.folder / EXE_NAME


def _kernel32():
    import ctypes
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _is_fixed_drive(folder: Path) -> bool:
    if os.name != "nt":
        return True  # headless unit tests; real entry points require Windows
    import ctypes
    from ctypes import wintypes
    api = _kernel32().GetDriveTypeW
    api.argtypes = [wintypes.LPCWSTR]
    api.restype = wintypes.UINT
    return bool(folder.anchor) and api(str(folder.anchor)) == 3  # DRIVE_FIXED


class _UpdateLock:
    """One native transaction per target, including across Windows sessions."""
    def __init__(self, target: Path):
        import ctypes
        from ctypes import wintypes
        self._k = _kernel32()
        self._k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        self._k.CreateMutexW.restype = wintypes.HANDLE
        self._k.CloseHandle.argtypes = [wintypes.HANDLE]
        self._k.CloseHandle.restype = wintypes.BOOL
        self._k.ReleaseMutex.argtypes = [wintypes.HANDLE]
        self._k.ReleaseMutex.restype = wintypes.BOOL
        key = hashlib.sha256(os.path.normcase(str(target)).encode("utf-8")).hexdigest()
        ctypes.set_last_error(0)
        self._handle = self._k.CreateMutexW(None, True, "Global\\GenesisDHUpdate-" + key)
        error = ctypes.get_last_error()
        if not self._handle:
            raise ctypes.WinError(error)
        if error == 183:  # ERROR_ALREADY_EXISTS, not owned by this helper
            self._k.CloseHandle(self._handle)
            raise UpdateError("Another update helper is active")

    def close(self) -> None:
        self._k.ReleaseMutex(self._handle)
        self._k.CloseHandle(self._handle)


class _ParentProcess:
    """Hold the exact process handle, with image and birth-time checks."""
    def __init__(self, pid: int):
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self._k = _kernel32()
        self._k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._k.OpenProcess.restype = wintypes.HANDLE
        self._k.CloseHandle.argtypes = [wintypes.HANDLE]
        self._k.CloseHandle.restype = wintypes.BOOL
        self._k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._k.WaitForSingleObject.restype = wintypes.DWORD
        self._k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self._k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self._k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        self._k.GetProcessTimes.restype = wintypes.BOOL
        self._handle = self._k.OpenProcess(0x00100000 | 0x1000, False, pid)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def image(self) -> Path:
        from ctypes import wintypes
        buf = self._ctypes.create_unicode_buffer(32768)
        count = wintypes.DWORD(len(buf))
        if not self._k.QueryFullProcessImageNameW(self._handle, 0, buf, self._ctypes.byref(count)):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        return Path(buf.value).resolve(strict=True)

    def birth(self) -> int:
        from ctypes import wintypes
        times = [wintypes.FILETIME() for _ in range(4)]
        if not self._k.GetProcessTimes(self._handle, *[self._ctypes.byref(t) for t in times]):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    def wait(self, ms: int) -> bool:
        result = self._k.WaitForSingleObject(self._handle, ms)
        if result == 0:
            return True
        if result == 258:
            return False
        raise self._ctypes.WinError(self._ctypes.get_last_error())

    def close(self) -> None:
        self._k.CloseHandle(self._handle)


def _process_birth(pid: int) -> int:
    process = _ParentProcess(pid)
    try:
        return process.birth()
    finally:
        process.close()


def _atomic_replace(source: Path, target: Path, backup: Path) -> None:
    import ctypes
    from ctypes import wintypes
    api = _kernel32().ReplaceFileW
    api.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    api.restype = wintypes.BOOL
    if not api(str(target), str(source), str(backup), 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _restart(target: Path) -> None:
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    proc = subprocess.Popen([str(target)], cwd=target.parent, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        if proc.wait(timeout=1.5) != 0:
            raise UpdateError("Builder restart failed")
    except subprocess.TimeoutExpired:
        pass


def signal_update_started(token: str) -> None:
    """Called only after the new frozen GUI has reached its first idle event."""
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise UpdateError("Invalid startup token")
    target = _current_target()
    h = _Handoff(target.parent, token)
    config = h.path(".json")
    if not _regular(config) or config.stat().st_size > 8192 or not _marker(h.path(".ready"), token, "ready") or not _marker(h.path(".go"), token, "go"):
        raise UpdateError("Invalid startup handoff")
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        digest, size = data["new_hash"], data["size"]
        if not isinstance(digest, str) or not HEX_256.fullmatch(digest) or type(size) is not int or not MIN_EXE_BYTES <= size <= MAX_EXE_BYTES or not _matches(target, digest, size):
            raise UpdateError("New executable did not verify")
        _write_exclusive(h.path(".started.tmp"), f"started:{token}")
        h.path(".started.tmp").rename(h.path(".started"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise UpdateError("Startup signal failed") from exc


def _restart_updated(h: _Handoff) -> None:
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    proc = subprocess.Popen([str(h.target), "--update-started", h.token], cwd=h.folder, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise UpdateError("New builder exited before GUI startup")
            if _marker(h.path(".started"), h.token, "started"):
                return
            time.sleep(0.1)
        raise UpdateError("New builder GUI startup timed out")
    except Exception:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        raise


def _restore(h: _Handoff, old_hash: str, log) -> None:
    backup = h.path(".previous.exe")
    temp = h.path(".restore.tmp")
    failed = h.path(".failed-new.exe")
    if not _matches(backup, old_hash):
        raise UpdateError(f"Verified backup unavailable: {backup}")
    for attempt in range(_RETRY_COUNT):
        if _matches(h.target, old_hash):
            return
        if not temp.exists():
            _copy_exclusive(backup, temp)
        if not _matches(temp, old_hash):
            raise UpdateError("Restoration copy invalid")
        try:
            if h.target.exists():
                if not _regular(h.target) or failed.exists():
                    raise UpdateError("Unsafe restoration destination")
                _atomic_replace(temp, h.target, failed)
            else:
                temp.rename(h.target)
            if not _matches(h.target, old_hash):
                raise UpdateError("Restoration verification failed")
            return
        except OSError:
            if attempt == _RETRY_COUNT - 1 or failed.exists():
                raise
            time.sleep(_RETRY_SECONDS)
    raise UpdateError("Restore timeout")


def _apply_transaction(h: _Handoff, staged: Path, old_hash: str, new_hash: str, size: int, log) -> bool:
    backup = h.path(".previous.exe")
    replacement = h.path(".replacement.tmp")
    atomic = h.path(".atomic-backup.exe")
    attempted = False
    try:
        if not _matches(h.target, old_hash) or not _matches(staged, new_hash, size):
            raise UpdateError("Files changed after parent exit")
        _copy_exclusive(h.target, backup)
        if not _matches(backup, old_hash):
            raise UpdateError("Backup verification failed")
        _copy_exclusive(staged, replacement)
        if not _matches(replacement, new_hash, size):
            raise UpdateError("Replacement copy invalid")
        for attempt in range(_RETRY_COUNT):
            if not _matches(h.target, old_hash) or not _matches(replacement, new_hash, size) or atomic.exists():
                raise UpdateError("Files changed during replacement")
            attempted = True
            try:
                _atomic_replace(replacement, h.target, atomic)
                break
            except OSError:
                if attempt == _RETRY_COUNT - 1 or not _matches(h.target, old_hash) or not replacement.exists() or atomic.exists():
                    raise
                time.sleep(_RETRY_SECONDS)
        if not _matches(h.target, new_hash, size) or not _matches(backup, old_hash) or not _matches(atomic, old_hash):
            raise UpdateError("Replacement did not verify")
        _restart_updated(h)
        log(f"Update complete; verified previous EXE: {backup}")
        # Successful only; the running helper .exe cannot be removed on Windows.
        for path in (staged, h.path(".ready"), h.path(".ready.tmp"), h.path(".go"), h.path(".go.tmp"),
                     h.path(".json"), h.path(".started"), h.path(".started.tmp")):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                log(f"Cleanup deferred: {path}: {exc}")
        return True
    except Exception as exc:
        log(f"Update failed: {exc}; staged: {staged}; backup: {backup}")
        if attempted:
            try:
                _restore(h, old_hash, log)
                log("Previous EXE restored")
            except Exception as restore_error:
                log(f"Rollback failed: {restore_error}; verified backup if available: {backup}")
        if _matches(h.target, old_hash):
            try:
                _restart(h.target)
            except Exception as restart_error:
                log(f"Start previous EXE manually: {restart_error}")
        return False


def _windows_frozen() -> bool:
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def run_apply_update(argv: list[str]) -> int:
    """Dispatch only argv after --apply-update; never fall through to normal GUI."""
    if not _windows_frozen() or len(argv) != 1 or not _TOKEN.fullmatch(argv[0]):
        return 2
    token = argv[0]
    raw = Path(sys.executable)
    try:
        if not _regular(raw) or raw.name != f".GenesisDH-update-{token}.helper.exe":
            return 2
        folder = raw.resolve(strict=True).parent
        if not _is_fixed_drive(folder) or _is_removable(folder) or any(_firmware_or_card(p) for p in (folder, *folder.parents)):
            return 2
        h = _Handoff(folder, token)
        config = h.path(".json")
        logfile = h.path(".log")
        if not _regular(config) or config.stat().st_size > 8192 or not _regular(logfile):
            return 2
    except OSError:
        return 2

    def log(message: str) -> None:
        # Windowed PyInstaller may not have a stdout stream. Log directly.
        try:
            with logfile.open("a", encoding="utf-8") as out:
                out.write(message + "\n")
        except OSError:
            pass

    parent = lock = None
    try:
        lock = _UpdateLock(h.target)
        data = json.loads(config.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) != {"pid", "birth", "staged", "old_hash", "new_hash", "size"}:
            raise UpdateError("Invalid helper configuration")
        pid, birth, name, old_hash, new_hash, size = (data[k] for k in ("pid", "birth", "staged", "old_hash", "new_hash", "size"))
        if (type(pid) is not int or not 0 < pid < 2**32 or type(birth) is not int or birth <= 0
            or not isinstance(name, str) or not _PENDING.fullmatch(name)
            or not isinstance(old_hash, str) or not HEX_256.fullmatch(old_hash)
            or not isinstance(new_hash, str) or not HEX_256.fullmatch(new_hash)
            or type(size) is not int or not MIN_EXE_BYTES <= size <= MAX_EXE_BYTES):
            raise UpdateError("Invalid helper arguments")
        staged = folder / name
        if not _matches(h.target, old_hash) or not _matches(staged, new_hash, size) or not _matches(raw, new_hash, size):
            raise UpdateError("Target, staged or helper hash mismatch")
        for suffix in (".ready", ".ready.tmp", ".go", ".go.tmp", ".started", ".started.tmp", ".previous.exe", ".replacement.tmp", ".atomic-backup.exe", ".restore.tmp", ".failed-new.exe"):
            if h.path(suffix).exists() or h.path(suffix).is_symlink():
                raise UpdateError("Helper path already occupied")
        parent = _ParentProcess(pid)
        if parent.image() != h.target or parent.birth() != birth:
            raise UpdateError("Parent process identity mismatch")
        _write_exclusive(h.path(".ready.tmp"), f"ready:{token}")
        h.path(".ready.tmp").rename(h.path(".ready"))
        if not parent.wait(_PARENT_WAIT_MS):
            raise UpdateError("Builder did not exit")
        if not _marker(h.path(".go"), token, "go"):
            raise UpdateError("Update handoff was not committed")
        if not _matches(raw, new_hash, size):
            raise UpdateError("Helper image changed")
        return 0 if _apply_transaction(h, staged, old_hash, new_hash, size, log) else 1
    except Exception as exc:
        log(f"Update helper stopped: {exc}")
        return 1
    finally:
        if parent is not None:
            parent.close()
        if lock is not None:
            lock.close()


def launch_update_helper(prepared: PreparedUpdate) -> Path:
    """Launch the verified new EXE as separate helper; caller must then exit."""
    _check_prepared(prepared)
    target = prepared.target_path
    token = uuid.uuid4().hex
    h = _Handoff(target.parent, token)
    helper, logfile = h.path(".helper.exe"), h.path(".log")
    proc = None
    log_created = False
    try:
        _write_exclusive(logfile, "Starting verified EXE helper\n")
        log_created = True
        if target != h.target:
            raise UpdateError("Unexpected target executable name")
        _copy_exclusive(prepared.staged_path, helper)
        if not _matches(helper, prepared.new_sha256, prepared.new_size):
            raise UpdateError("Helper copy verification failed")
        _write_exclusive(h.path(".json"), json.dumps({
            "pid": os.getpid(), "birth": _process_birth(os.getpid()),
            "staged": prepared.staged_path.name, "old_hash": prepared.old_sha256,
            "new_hash": prepared.new_sha256, "size": prepared.new_size,
        }))
        env = os.environ.copy()
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        proc = subprocess.Popen([str(helper), "--apply-update", token], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=target.parent, env=env,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        # Allow time for PyInstaller onefile extraction and hash validation.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise OSError("Update helper exited before readiness")
            if _marker(h.path(".ready"), token, "ready"):
                _write_exclusive(h.path(".go.tmp"), f"go:{token}")
                h.path(".go.tmp").rename(h.path(".go"))
                return logfile
            time.sleep(0.1)
        raise OSError("Update helper readiness timeout")
    except (OSError, ValueError, UpdateError) as exc:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if log_created:
            try:
                with logfile.open("a", encoding="utf-8") as output:
                    output.write(f"Helper launch failed: {exc}\n")
            except OSError:
                pass
        raise UpdateError(f"교체 도우미 실행 실패. 기존 EXE 및 검증본 유지. 로그: {logfile}") from exc
