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

__version__ = "1.2.3"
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
    return os.name == "nt" and bool(getattr(sys, "frozen", False)) and Path(sys.executable).suffix.lower() == ".exe"


def _current_target() -> Path:
    if not can_auto_update():
        raise UpdateError("Windows EXE 실행에서만 자동 교체를 지원합니다.")
    try:
        target = Path(sys.executable).resolve(strict=True)
        if not target.is_file():
            raise OSError("EXE missing")
        if _is_removable(target.parent) or any(
            _firmware_or_card(folder) for folder in (target.parent, *target.parent.parents)
        ):
            raise UpdateError("SD, 펌웨어 또는 설치 패키지 폴더에서는 EXE 자동 교체를 지원하지 않습니다. PC 폴더에서 실행하세요.")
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
        # New file plus two independently retained copies of the previous EXE.
        if shutil.disk_usage(target.parent).free < release.exe_size + 3 * target.stat().st_size + 1024 * 1024:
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
            or prepared.staged_path.is_symlink()
            or prepared.staged_path.stat().st_size != prepared.new_size
            or _sha256_file(prepared.staged_path) != prepared.new_sha256
            or _sha256_file(target) != prepared.old_sha256
        ):
            raise UpdateError("기존 EXE 또는 검증한 파일이 변경되었습니다.")
    except OSError as exc:
        raise UpdateError("교체 전 파일 확인에 실패했습니다.") from exc


# Local-only helper, bundled as Python text rather than a separately fetched
# script. No elevation and no execution-policy override. File.Replace uses
# same-volume atomic replacement; the independent verified backup remains even
# if restoring the original path fails (e.g. a second disk error).
_HELPER = r'''
param(
    [Parameter(Mandatory=$true)][int]$ParentPid,
    [Parameter(Mandatory=$true)][string]$Target,
    [Parameter(Mandatory=$true)][string]$Staged,
    [Parameter(Mandatory=$true)][string]$OldHash,
    [Parameter(Mandatory=$true)][string]$NewHash,
    [Parameter(Mandatory=$true)][string]$Ready,
    [Parameter(Mandatory=$true)][string]$Go,
    [Parameter(Mandatory=$true)][string]$Backup,
    [Parameter(Mandatory=$true)][string]$AtomicBackup,
    [Parameter(Mandatory=$true)][string]$RestoreTemp,
    [Parameter(Mandatory=$true)][string]$FailedNew
)
$ErrorActionPreference = 'Stop'
function Hash([string]$Path) { (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() }
function MatchHash([string]$Path, [string]$Expected) {
    try { return ((Test-Path -LiteralPath $Path -PathType Leaf) -and ((Hash $Path) -eq $Expected)) }
    catch { return $false }
}
function RestoreOld {
    if (MatchHash $Target $OldHash) { return }
    if (-not (MatchHash $Backup $OldHash)) { throw "Verified backup unavailable: $Backup" }
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if (MatchHash $Target $OldHash) { return }
        if (-not (Test-Path -LiteralPath $RestoreTemp)) {
            [IO.File]::Copy($Backup, $RestoreTemp, $false)
        }
        if (-not (MatchHash $RestoreTemp $OldHash)) { throw "Restoration copy invalid: $RestoreTemp" }
        try {
            if (Test-Path -LiteralPath $Target -PathType Leaf) {
                if (Test-Path -LiteralPath $FailedNew) { throw "Failed new output path occupied" }
                [IO.File]::Replace($RestoreTemp, $Target, $FailedNew, $false)
            } else {
                [IO.File]::Move($RestoreTemp, $Target)
            }
            if (-not (MatchHash $Target $OldHash)) { throw "Restore verification failed: $Backup" }
            return
        } catch {
            if (MatchHash $Target $OldHash) { return }
            if ($attempt -eq 39 -or (Test-Path -LiteralPath $FailedNew)) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
}
function StartBuilder {
    $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
    $process = Start-Process -FilePath $Target -WorkingDirectory ([IO.Path]::GetDirectoryName($Target)) -PassThru
    if ($process.WaitForExit(1500) -and ($process.ExitCode -ne 0)) { throw "Builder restart failed: $($process.ExitCode)" }
}
$replaceAttempted = $false
$parentExited = $false
$handoffCommitted = $false
try {
    $folder = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Target))
    foreach ($path in @($Staged, $Ready, $Go, ($Go + '.tmp'), $Backup, $AtomicBackup, $RestoreTemp, $FailedNew)) {
        if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($path)) -ne $folder) {
            throw "Paths must be in the same directory"
        }
    }
    if (($OldHash -notmatch '^[0-9a-f]{64}$') -or ($NewHash -notmatch '^[0-9a-f]{64}$')) {
        throw "Invalid hash parameters"
    }
    if ([IO.Path]::GetFileName($Staged) -notmatch '^\.GenesisDH-update-[0-9a-f]{32}\.pending$') {
        throw "Invalid staged filename"
    }
    foreach ($path in @($Ready, $Go, ($Go + '.tmp'), $Backup, $AtomicBackup, $RestoreTemp, $FailedNew)) {
        if (Test-Path -LiteralPath $path) { throw "Update path already exists: $path" }
    }
    if (-not (MatchHash $Target $OldHash) -or -not (MatchHash $Staged $NewHash)) {
        throw "Files changed before helper handshake"
    }
    $parent = Get-Process -Id $ParentPid -ErrorAction Stop
    [IO.File]::WriteAllText($Ready, 'ready')
    if (-not $parent.WaitForExit(120000)) { throw "Builder did not exit; update canceled" }
    $parentExited = $true
    if (-not (Test-Path -LiteralPath $Go -PathType Leaf) -or [IO.File]::ReadAllText($Go) -ne 'go') {
        throw "Update handoff was not committed; replacement canceled"
    }
    $handoffCommitted = $true
    if (-not (MatchHash $Target $OldHash) -or -not (MatchHash $Staged $NewHash)) { throw "Files changed before replacement" }

    # Preserve a separate verified backup before the first atomic replacement.
    [IO.File]::Copy($Target, $Backup, $false)
    if (-not (MatchHash $Backup $OldHash)) { throw "Backup verification failed: $Backup" }
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if (-not (MatchHash $Target $OldHash) -or -not (MatchHash $Staged $NewHash)) {
            throw "Files changed during replacement retry"
        }
        if (Test-Path -LiteralPath $AtomicBackup) { throw "Atomic backup path occupied: $AtomicBackup" }
        $replaceAttempted = $true
        try {
            [IO.File]::Replace($Staged, $Target, $AtomicBackup, $false)
            break
        } catch {
            if ($attempt -eq 39 -or -not (MatchHash $Target $OldHash) -or -not (Test-Path -LiteralPath $Staged -PathType Leaf) -or (Test-Path -LiteralPath $AtomicBackup)) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not (MatchHash $Target $NewHash) -or -not (MatchHash $Backup $OldHash)) {
        throw "Replacement did not verify"
    }
    StartBuilder
    # Commit point: no recovery path removes handshake or backup files.
    foreach ($marker in @($Ready, $Go, ($Go + '.tmp'))) {
        try {
            if (Test-Path -LiteralPath $marker -PathType Leaf) {
                Remove-Item -LiteralPath $marker -ErrorAction Stop
            }
        } catch { Write-Output "Handshake marker cleanup failed: $marker : $_" }
    }
    Write-Output "Update complete; previous EXE retained at $Backup"
    exit 0
} catch {
    Write-Output "Update failed: $_"
    if ($replaceAttempted) {
        try { RestoreOld; Write-Output "Previous EXE restored: $Target" }
        catch { Write-Output "Restore failed: $_ ; verified backup (if available): $Backup" }
    }
    if ($parentExited -and $handoffCommitted -and (MatchHash $Target $OldHash)) {
        try { StartBuilder } catch { Write-Output "Please start the previous EXE manually: $Target" }
    }
    Write-Output "Backup: $Backup ; atomic backup: $AtomicBackup ; staged: $Staged"
    exit 1
}
'''


def launch_update_helper(prepared: PreparedUpdate) -> Path:
    """Start and handshake with helper, then caller must immediately exit GUI.

    Returns unique log path. On policy/security/handshake failure this raises
    UpdateError while the original EXE remains running; no replacement occurs.
    """
    _check_prepared(prepared)
    target = prepared.target_path
    token = uuid.uuid4().hex
    stem = target.parent / f".GenesisDH-update-{token}"
    path = lambda suffix: Path(str(stem) + suffix)
    helper = path(".ps1")
    ready = path(".ready")
    go = path(".go")
    go_temp = path(".go.tmp")
    log = path(".log")
    backup = path(".previous.exe")
    atomic_backup = path(".atomic-backup.exe")
    restore_temp = path(".restore.tmp")
    failed_new = path(".failed-new.exe")
    proc = None
    try:
        with helper.open("x", encoding="utf-8-sig") as output:
            output.write(_HELPER)
        system_root = os.environ.get("SystemRoot")
        if not system_root:
            raise OSError("SystemRoot unavailable")
        powershell = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not powershell.is_file():
            raise OSError("Windows PowerShell unavailable")
        args = [str(powershell), "-NoProfile", "-NonInteractive", "-File", str(helper),
                "-ParentPid", str(os.getpid()), "-Target", str(target),
                "-Staged", str(prepared.staged_path), "-OldHash", prepared.old_sha256,
                "-NewHash", prepared.new_sha256, "-Ready", str(ready), "-Go", str(go),
                "-Backup", str(backup), "-AtomicBackup", str(atomic_backup),
                "-RestoreTemp", str(restore_temp), "-FailedNew", str(failed_new)]
        with log.open("xb") as output:
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.STDOUT, cwd=target.parent,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise OSError("업데이트 도우미 실행 실패 (PowerShell 정책 또는 접근 권한 확인)")
            if ready.is_file() and ready.read_text(encoding="utf-8") == "ready":
                # Commit only after the readiness handshake. Atomic publication
                # of the marker prevents a timed-out helper from later updating
                # if termination failed, even when the user eventually exits.
                with go_temp.open("x", encoding="utf-8") as output:
                    output.write("go")
                    output.flush()
                    os.fsync(output.fileno())
                go_temp.rename(go)
                return log
            time.sleep(0.1)
        raise OSError("업데이트 도우미 응답 시간 초과")
    except (OSError, ValueError) as exc:
        if proc is not None and proc.poll() is None:
            # The parent remains alive; helper cannot commence replacement.
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        raise UpdateError(f"교체 도우미 실행 실패. 기존 EXE 유지. 로그: {log}") from exc
