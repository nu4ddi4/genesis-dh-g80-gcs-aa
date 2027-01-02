# 변경 이력 (Changelog)

## 미출시 — 1회성 순정 부팅 업데이트 (`DISABLE_GCS_ONCE`)

- **1회성 마커 `DISABLE_GCS_ONCE` (`installer/recovery_guard_v1.sh`·`installer/install_gcs_v1.sh`·`installer/AppUpgrade`)**: 지속형 `DISABLE_GCS`·`UNINSTALL_GCS` 동작은 그대로 두고, `DISABLE_GCS` 다음 우선순위로 1회성 마커를 추가했습니다. 가드가 마커를 원자적으로 소모(`.done.<pid>` + `sync`)하고 딱 한 번 순정 부팅하므로 다음 부팅은 자동으로 G80으로 돌아갑니다. `/app`이 이미 마운트된 상태로 업데이트를 누르면 설치기는 `NEEDS_STOCK_REBOOT=1`·exit 10으로 구분하고, `AppUpgrade`는 주황 배너 `REBOOT TO STOCK FIRST`를 표시하며 안전 조건을 모두 만족할 때만 `DISABLE_GCS_ONCE`를 생성합니다. 구버전 가드(MD5 allowlist)는 Step 5에서 temp 복사·MD5·`dash -n`·`sync`·원자적 `mv`로 마이그레이션하고, 미확인 가드는 기존처럼 중단합니다. PC 마법사는 이미 패치된 SD 업데이트에서 `DISABLE_GCS_ONCE`를 기본 켜짐으로 제안하고 Step 3 추가 옵션·SD 마커 관리에서도 1회성/지속형을 구분해 직접 켜고 끌 수 있습니다. `MD5_APPUPGRADE_SH`·`MD5_RECOVERY_GUARD_SH` 및 v27.1.6/v27.1.7 prior 템플릿 갱신. Xvfb 스크린샷은 로컬 `xvfb` 부재로 생략(미검증 항목은 [문서](docs/ONE_SHOT_OTA_UPDATE.md) 참고)

## 미출시 — 정적 감사 후속 (B1·B2·B3·B4·B7·B9·B11)

- **B1 `installer/boot_hook_v1.sh`**: `RESET_GCS_WATCHDOG` 마커를 처리한 뒤 `.done`으로 개명(이미 `.done`이 있으면 타임스탬프 부여)해 잔존 마커가 3-Strike 워치독을 영구 무력화하지 않도록 수정. `/navi`가 ro면 일시 `remount,rw` 후 반드시 `remount,ro` 복원
- **B2 `installer/post_boot_v1.sh`**: +35초 워치독 헬스체크에 `AppProjection` 생존 확인 추가(`/proc/<pid>/exe`가 `.real/AppProjection`인지 확인해 래퍼 셸 오탐 방지)
- **B3 `installer/install_gcs_v1.sh` + `tools/build_sd_*.py`**: `boot_hook_v1.sh`·`post_boot_v1.sh`도 Step 1 MD5 검증 대상에 포함(20 → 22개), 빌더가 렌더된 두 스크립트의 MD5를 주입(빌드 종속 변수 5 → 7개)
- **B4 `installer/install_gcs_v1.sh`**: `rc.sysinit` `mv` 반환값 확인 — 실패 시 에러 로그, `remount,ro` 복원 후 `exit 1`; `sync`·`remount,ro` 결과도 로그에 기록
- **B7 `installer/install_gcs_v1.sh`**: 락 획득 직후 `trap ... 0`으로 모든 종료 경로에서 `/tmp/dh_gcs_v1_install.lock` 정리(이미 실행 중인 다른 인스턴스의 락은 건드리지 않음)
- **B9 `installer/AppUpgrade`**: 설치 실패(exit code ≠ 0) 시 600초 대신 20초만 대기 후 AppUpgrade 해제
- **B11 `src/hud_bridge/navi_tbt_guard.c`**: `/tmp/navi_tbt_guard.log`에 512 KiB 상한 — 초과 시 raw `lseek`/`ftruncate` syscall로 truncate 후 재사용(libc·새 외부 심볼 없음)
- **설치 완료 기록·성공 후 대기 단축 (`installer/install_gcs_v1.sh`·`installer/AppUpgrade`)**: `install_v1_report.txt`에 시작 줄 외에 완료 줄 `End: <시각> (elapsed=<초>s)`를 남깁니다. `AppUpgrade`는 설치 성공(exit 0)·트리거 정리 성공·SD `ro` 복원·`sync`가 모두 확인되면 남은 600초를 채우지 않고 `HOLD_AFTER_SUCCESS_S=60`초만 유지한 뒤 종료합니다(정리·복원·sync 중 하나라도 실패하면 기존 600초 예산 유지). `MD5_APPUPGRADE_SH` 핀도 새 `AppUpgrade` 해시로 갱신. 포크 버전을 27.1.5로 올림
- **설치 진행 배너 (`installer/AppUpgrade`·`installer/install_gcs_v1.sh`)**: 설치 중 X11 오버레이로 10/45/90% 진행 단계와 완료(100%, 녹색)/실패(적색)를 표시합니다. `AppUpgrade`에 Python 2.6/2.7/3 호환 ctypes·libX11 렌더러를 내장하며 새 SD 산출물은 없습니다. 상태 파일 `/tmp/dh_gcs_progress`는 원자적으로 갱신되고, Python·X11 부재나 상태 손상 시에도 설치는 계속됩니다. `AppCamera` 창이 보이면 배너를 숨깁니다. 녹색은 수신 확인·exit 0·트리거 정리·`ro` 복원·`sync`가 모두 성공했을 때만 표시합니다. Xvfb 캡처와 미검증 항목은 [설치 진행 배너 문서](docs/INSTALL_PROGRESS_BANNER.md) 참고. 포크 버전을 27.1.6으로 올림

## v1.2.3 (순정 내비 SD 오류·호환 불가 업데이트 근본 해결 + 2015 DH CarPlay 개선)

- **순정 내비 `SD 카드의 상태를 확인해 주십시오` 근본 해결 (`libnavi_tbt_guard.so` v49)**
  - 실차 `dmesg` 분석 결과, `APPNAVI_v24`(`2026-07-28`)가 구형 DH SD 카드 `LIBIENGINE1.so`(예: `2025-02-14`)와 엔진 핸드셰이크 키 불일치(`H20260727_bb1fdd8` ≠ `H20250214_8761b6a`)로 `vc == NULL` 상태에서 5회 연속 `SIGSEGV (0x080f1f00)` 종료되던 문제 수정
  - `iEngine::mnCheckEngineVersion`을 `LD_PRELOAD` 인터포즈하여 로드된 `LIBIENGINE1.so`의 `GetVersionString()`과 안전하게 브릿징 (전체 `iEngine*` vtable 1,636 슬롯 및 5개 `/navi/Lib/*.so` ABI 차이 0건 검증 완료)
- **SD 카드 핫스왑 `umount /navi` `EBUSY` → `/dev/mmcblk1` 문제 해결 (`UIStateManagerDaemon_v30`)**
  - `/navi/Bin/AppNavi` 바인드 마운트를 완전히 제거하고 `QProcess::start`를 `/app/bin/AppNavi` 래퍼로 리다이렉트
- **패치 차량 `호환되지 않는 업데이트 파일입니다` 해결 (`UIStateManagerDaemon_v30`)**
  - `CheckUpgradeVersion`의 `DHPE != DH` 분기를 우회(XML 파싱 및 `KOR` 지역 검사는 유지)하여 `v1.2.3` 이후 `DISABLE_GCS` 없이 바로 업데이트 가능
  - 부팅/핫플러그 스캔 시 신버전(`3`) 판정으로 매번 자동 업데이트 팝업(`0x081c0d30`)이 뜨던 분기(`0x080f6cde`, `0x0817ad71`)를 `jmp`로 우회(수동 `[설정 → 일반 → SW정보/업데이트 → 업데이트]`는 유지)
- **2015 DH (`HW 0x0b`) Apple CarPlay 호환성 개선**
  - `UIStateManagerDaemon_v30`: `OnHandleCarplayEnabled` / `OnHandleAndroidAutoEnabled` 상태 갱신 순서 버그 수정 (홈 아이콘 `폰 프로젝션` 고착 해결)
  - `install_gcs_v1.sh`: `HW >= 0x0b`에서 순정 G80 `libiPodController.so.1.0.0` 자동 선택
  - `mdnsd` 24% CPU 스핀 루프 수정: `/app/bin/mdnsd` 복사 제거 및 기존 잔여 파일 삭제 (`post_boot.sh`가 1회 실행하므로 `UIStateManagerDaemon`의 `OnBonjourServiceDeamonFinished` 30ms 재실행 루프 차단)
  - `libaa_hud_bridge.so` v50: `/proc/self/exe` 기준 `AppProjection` 전용 스코핑 (자식 `iAP2Service` `LD_PRELOAD` 누수 차단)
- **고속도로 안전구간 자동감속(SCC) 트리거 복구 (`APPNAVI_v25`)**
  - `EventSCCMsgTriggerEventReceived`(`0x080ce14c`)의 `0x31c <= 2` 조건(`jbe`)을 `jmp`로 패치해 `DH18MY`(`0x31c=5`)에서도 순정 DH SCC 자동감속 스레드가 정상 동작하도록 복구
- **AA/Apple CarPlay 음량 균형 + 실시간 UI 슬라이더 연동 + 표시값 유지 (`asound_v27.conf`, `boot_hook_v1.sh`, `post_boot_v1.sh`)**
  - `asound_v27.conf`: `AA_Media`/`CP_Media`(`-21.0..0.0 dB`), `AA_Guidance`/`CP_Navi`/`CP_Voice`/`CP_Phone`(`-4.0..+14.0 dB`), 0..45단계(`resolution 46`) ALSA `softvol` 구성
  - `boot_hook_v1.sh`: 부팅 시 `AppSettings` AA/CarPlay 볼륨 QML에 `$OV/aa_vol.conf` 저장값을 주입해 DH MICOM `10/0` 초기화 응답에도 UI 표시값 유지
  - `post_boot_v1.sh`: 부팅 시 softvol 워밍업 + 초기값 적용 및 `/tmp/dh_aa_vol_sync.py`로 `/log_data/log/log.log` 슬라이더/초기화 조작을 `amixer`에 실시간 반영·영구 저장 (선택적 `/navi/AA_VOL.txt` 감시 포함)
- **내비게이션 `안내 효과음` 음량 고정 현상 해결 (`librpmclient_v18.so`)**
  - `RPMClientSetAudioVolume` 트램폴린이 `EVolumeMode >= 0x0f`를 모두 `0x00`(미디어 볼륨)으로 덮어써 `AppNavi`의 안내 효과음(`0x70`) 변경 요청이 유실되던 문제 수정 (`0x70`/`0x71` 패스스루 허용)
- **GUI `[SD 카드 점검]` 및 진단 로그 개선**
  - `tools/collect_logs.py` / `tools/gui_builder.py`: `FAT32`, `.lge.upgrade.xml`(`DH.` vs `DHPE.`), `BIN/APPNAVI`, `LIB/LIBIENGINE1.so` 사전 점검 및 G80 폴더 직접 덮어쓰기 방지
  - `installer/post_boot_v1.sh`: `HW version`·주요 MD5 추가, `proj_uish.log`/`dmesg_key.txt` 분리 저장

## v1.2.2 (버그 제보 양식 + 주행 중 진단 로그 수집 + GUI 로그 묶기)

- **GitHub Issue Forms (`.github/ISSUE_TEMPLATE/`) 추가**
  - `bug_report.yml`: 증상 분류, 버전/DPI, 차량/오디오/HUD, 스마트폰/내비 앱, 재현 절차, `.zip`/사진 첨부란, 확인 체크리스트
  - `feature_or_question.yml`: 기능 제안 및 사용법/DPI 질문 양식
  - `config.yml`: README / `KNOWN_ISSUES.md` / 복구 가이드 바로가기
- **차량 주행 중 `GCS_DIAG` 라이브 로그 백업 (`installer/post_boot_v1.sh`)**
  - `GCS_DIAG` 마커가 있을 때만 부팅 +35초 스냅샷(활성 `AA_DPI` 포함) + **30초마다** `proj_logs/live_diag/` 백업 후 즉시 `ro` 리마운트 (`GCS_DIAG` 없으면 SD 쓰기 0회)
- **1-Click 버그 로그 묶기 (`tools/collect_logs.py` + `tools/gui_builder.py`)**
  - GUI에 `[SD에 GCS_DIAG 만들기]`, `[버그 로그 묶기 (.zip)]`, `[GitHub 버그 제보 열기]` 버튼 추가
  - 진단 로그·마커 요약만 수집(OEM 바이너리/맵 제외), 한국 휴대폰 번호 패턴 자동 마스킹, 파일당 1 MB 상한

## v1.2.1 (DPI 프리셋·기본값 정합화)

- `liblinux-head-unit_v21.so` 실제 패치 값(`0xe72e: 0xf0 -> 0xbe`, 1280×720)에 맞춰 **`190`을 패치 기본값(추천)** 으로 명시하고 기본 선택값 변경 (`AA_DPI.txt` 미생성)
- **`240`을 순정 기본값 프리셋**으로 명시 (`AA_DPI.txt`에 `240` 생성 → 런타임 오버라이드 `190 → 240`)
- `HOW_TO_INSTALL.txt`, `README.md`, `docs/ARCHITECTURE.md`, `--aa-dpi` 도움말 동기화

## v1.2.0 (Windows 네이티브 1-Click GUI 빌더 + Android Auto DPI 조절 + GitHub Actions CI)

- **WSL·터미널·관리자 권한 불필요 Windows 1-Click GUI 빌더 (`tools/gui_builder.py` / `GenesisDH_Builder.exe`)**
  - 순수 Python 기반 LGU RSA-2048 + AES-128-ECB CTR-XOR 랜덤 액세스 복호화, Partclone v1 블록 매퍼, 읽기 전용 Ext4 파서(`tools/native_extractor.py`) 구현
  - 3.2 GB 임시 ext4 파일 없이 `rootfs.img`에서 직접 결정론적 GNU tar 스트리밍 (`tools/build_sd_native.py`) — Windows 네이티브 기준 전체 빌드 **약 20초**
- **Android Auto DPI 조절 기능 (`libaa_hud_bridge.so` v49)**
  - `VideoSink::addSupportedConfiguration(int, int, int, int, int)` 런타임 후킹으로 `100`~`260` DPI 범위 안전 오버라이드 (범위 외 값 무시)
  - SD 카드 `/navi/AA_DPI.txt` 실시간 우선 적용 + `install_gcs_v1.sh` 설치 시 `/usr_data/dh_gcs_v1/aa_dpi.conf` 영구 저장 폴백
  - 단위 테스트 **Test 10** 추가 (기본 240, 숫자 `160`, `# comment\r\nDPI=140`, 범위 외 값 무시)
  - 엄격한 32비트 ABI 게이트(`NEEDED_CNT=1`, `dlsym@GLIBC_2.0`, `dlopen@GLIBC_2.1`) 및 실제 32비트 `libdbus-1` 테스트 통과
- **GitHub Actions 자동 빌드 & 릴리스 CI (`.github/workflows/release.yml`)**
  - `ubuntu-latest`: i386 브릿지 컴파일, ABI 게이트, 단위/실제 D-Bus 테스트, 설치 스크립트 `dash -n` 검사
  - `windows-latest`: `GenesisDH_Builder.exe` 단일 실행 파일 패키징 + `SHA256SUMS.txt` 생성 + GitHub Release 자동 첨부 (DMCA-safe: OEM 파일 0개)

## v1.1.0 (실차 콜드부팅 검증 완료 — 오픈소스 최초 공개)

- **DMCA-Safe 오픈소스 저장소 및 1-Click PC 빌더 공개**
  - 공식 `GENESIS_G80_2018_DIS_GCS` 펌웨어에서 키와 복호화 도구를 로컬 추출해 20/20 MD5 검증 SD 카드 패키지를 생성하는 `tools/build_sd_package.py` / `.sh` / `.bat` 추가
  - 13개 ELF 바이너리(총 2,219 바이트 변경) 선언형 패치 매니페스트(`patches/binary_patches.json`) 및 ALSA 패치 규칙(`patches/asound_patch.json`) 분리
- **영구 HUD/클러스터 TBT + iPod 미디어 브릿지 통합 (`v48`)**
  - `AppProjection` 영구 래퍼(`/app/bin/AppProjection` → `.real/AppProjection`) 및 `AppNavi` 영구 래퍼(`AppNavi.wrap` → `/navi/Bin/AppNavi`) 내장
  - **AA 화면 이탈 vs 세션 종료 분리 (`v48`)**: `CAndroidAutoInterface::stopProjection()` 후킹 제거, `deinitProjection()`, `CAndroidAutoMain::shutdown()`, `GalReceiver::shutdown()`만 후킹하여 홈/지도/후방카메라 이동 시 HUD·미디어·트랙이 지워지지 않도록 수정
  - **ACC-off 웜 스탠바이 고착 수정 (`v47`)**: `emit_idle_clear()` 스핀락 데드락 잠재 버그 수정, 동일 핸들 기반 D-Bus 재연결, `addDiscoveryInfo` 구 데이터 클리어, `onChannelOpened` `RECLEAR_ON_NAV_RECONNECT`, `0x8003 ACTIVE` `0→1` 시 `queue_boot_complete()` 무조건 호출
  - **클러스터 iPod 미디어 정밀화 (`v44`–`v48`)**: `×`, `♡`, `˚` 등 지원 기호 허용, 실측 글자폭 기반 마키 스크롤(`MARQUEE_FIT_WIDTH=214U`, `MARQUEE_END_WIDTH=186U`)로 `Chu♡Chu♡Chu (feat. task)` 등 애매한 길이 문자열이 스크롤 없이 깔끔하게 고정 표시됨
- **설치기 및 진단 개선 (`v1.1`)**
  - `install_gcs_v1.sh`: 콜드 재설치 시 기존 `/usr_data/dh_gcs_v1` 회수 가능 공간 계산 반영, 설치 완료 재부팅 전 `DISABLE_GCS` 자동 해제(`DISABLE_GCS.done`)
  - `post_boot.sh`: `AppProjection`, `AppNavi`, `Xorg`, `dhavn_wm`, `UIStateManagerDaemon` 균등 `-5` 우선순위, `GCS_DIAG` 브릿지/가드 로그 및 MD5 수집 추가
  - 실차 `v1_cold_boot_diag.txt` 검증: `BRIDGE_V48_LOADED`, `NAVI_GUARD_V48_LOADED`, `TX_VERSION_REQ 1.6`, `TX_BOOT_COMPLETE ok=1`, `Watchdog count: 0`, `FreezeFB=0` 활성 확인

## v1.0 (내부 검증 버전)

- `/usr_data/dh_gcs_v1` 격리 오버레이 및 `/etc/rc.d/rc.sysinit` 가역적 1줄 훅 구축
- 3중 안전장치(`UNINSTALL_GCS`, `DISABLE_GCS`, 3-Strike Watchdog) 도입
- G80 2018 GCS UI (`DHPE.KOR.SOP.03.057`), Android Auto 오디오/볼륨/자동재생/알림, G80 2018 전자매뉴얼 통합 (`v28`)
