# 변경 이력 (Changelog)

## 미출시 — `needs-car-test` (실차/CI 검증 필수 — `main` 전체 포함)

> `main`의 모든 수정(B3, B4, B7, B8, B9, 개인정보 마스킹, 타 패치 경고/가이드)을 포함한다. 아래 항목은 부팅 훅·워치독·32비트 `LD_PRELOAD` 가드 동작을 바꾸므로 i386 CI와 실차 검증 후에만 릴리스에 반영한다.

- **B1 `installer/boot_hook_v1.sh`**: `RESET_GCS_WATCHDOG` 마커를 처리한 뒤 `.done`으로 개명(이미 `.done`이 있으면 타임스탬프 보존)해 잔존 마커가 3-Strike 워치독을 영구 무력화하지 않도록 수정. `/navi`가 ro면 일시 `remount,rw` 후 반드시 `remount,ro` 복원
- **B2 `installer/post_boot_v1.sh`**: +35초 워치독 헬스체크에 `AppProjection` 생존 확인 추가(`/proc/<pid>/exe`가 `.real/AppProjection`인지 확인하고, `readlink` 값을 못 읽으면 `pidof` 매치를 폴백으로 인정해 래퍼 셸 오탐 방지)
- **B5 `installer/boot_hook_v1.sh` + `installer/post_boot_v1.sh`**: 35초 미만 반복 시동 오탐 완화 — 영구 상태 파일 `.boot_phase`(`boot` → post_boot 시작 시 `alive` → +35초 통과 시 `ok`, 실패 시 `fail`)를 도입해 `alive`에서 끝난 부팅(빠른 시동 OFF/ON)은 스트라이크로 세지 않고, +35초까지 갔다가 실패한 `fail` 또는 post_boot가 시작되지 않은 `boot`만 카운트. 카운터 증가/리셋/유예 `klog` 로그를 명확히 함
- **B6 `installer/boot_hook_v1.sh`**: `.boot_fail_count` 쓰기 실패(예: `/usr_data` 가득 참) 시 `klog` 경고 + `/tmp/dh_gcs_v1_counter_write_failed` 기록(무음 실패 방지)
- **B11 `src/hud_bridge/navi_tbt_guard.c`**: `/tmp/navi_tbt_guard.log` 512 KiB 상한 — 초과 시 raw `lseek`/`ftruncate` syscall로 truncate 후 재사용(libc·새 외부 심볼 없음)
- **B13 `src/hud_bridge/navi_tbt_guard.c`**: `*(u32*)0x08070240` 시그니처를 읽기 전에 raw syscall `open`/`read`/`close`로 `/proc/self/maps`를 파싱(고정 스택 버퍼, malloc 없음)해 해당 주소가 `r` 권한으로 매핑된 경우에만 읽도록 가드
- **B10 `installer/post_boot_v1.sh`**: `aplay` 무음 keepalive opt-out 마커(`DISABLE_KEEPALIVE` / `NO_KEEPALIVE`, `.txt`·소문자 변형) 추가 — 마커가 있으면 keepalive를 건너뛰고 klog 기록, 없으면 기존 기본 동작 그대로 유지
- **B12 `src/hud_bridge/aa_hud_bridge.c`**: `g_worker_started` 무락 읽기를 `q_lock` 안 스냅샷으로 수정, 워커·메인 간 공유 상태(도로/목적지 문자열·길이·maneuver 상태·OEM 검색 상태·suppressed guidance 상태 등)를 `q_lock`으로 보호, `q_lock`/`can_lock`은 짧은 pause spin 후 raw i386 `sched_yield`(158) syscall로 양보 — 새 외부 libc 심볼 없음(ABI 게이트 유지)
- **`GCS_SELFTEST` 실차 셀프테스트 리포트 (`installer/post_boot_v1.sh`)**: SD 최상위 `GCS_SELFTEST`(또는 `.txt`/소문자) 마커가 있을 때만 +35초 헬스체크 직후 `/navi/gcs_selftest_report.txt`에 B2·B5·B6·B11·B13 결과, B10 keepalive 상태, B1 수동 확인 안내를 `[PASS]/[WARN]/[FAIL]/[INFO]`로 기록. 마커 없으면 SD 쓰기 0회, 쓰기/리마운트 실패에도 부팅·워치독 흐름은 계속 진행
- **MD5 재계산**: 수정된 `boot_hook_v1.sh`·`post_boot_v1.sh` 바이트 기준으로 `install_gcs_v1.sh`의 `MD5_BOOT_HOOK_SH`·`MD5_POST_BOOT_SH` 갱신

### 실차/CI 검증 체크리스트 (`needs-car-test`)
- [ ] GitHub Actions `build-bridges`: i386 컴파일, `NEEDED`=`libdl.so.2` 1개, 허용 `UND`=`dlsym@GLIBC_2.0`·`dlopen@GLIBC_2.1`만 통과
- [ ] CI 단위 테스트(mock env) + 실제 32비트 `libdbus-1.so.3` 테스트 통과
- [ ] `sh -n`/`dash -n` 4개 설치 스크립트, Python `py_compile` 통과
- [ ] `RESET_GCS_WATCHDOG` SD 마커로 부팅 → `.boot_fail_count`=0, 마커가 `.done`으로 개명(이미 있으면 타임스탬프), `/proc/mounts`에서 `/navi`가 `ro` 복원 확인
- [ ] +35초 헬스체크에서 `UISH`·`WM`·`AP(.real/AppProjection)` 모두 생존 시 카운터 0 리셋·`/tmp/dh_gcs_v1_boot_ok`에 `AP=` 포함 확인
- [ ] 35초 미만 시동 OFF/ON 3회 반복 후 다음 부팅에서 오버레이가 정상 부팅되고 `.boot_fail_count`가 증가하지 않는지 확인(오탐 완화)
- [ ] +35초 헬스체크 실패(`fail`) 3회 누적 → 4번째 부팅에서 순정 DH로 폴백 확인(기존 워치독 유지)
- [ ] `/usr_data` 쓰기 실패 상황에서 `klog` 경고와 `/tmp/dh_gcs_v1_counter_write_failed` 생성 확인
- [ ] 장시간 AA 주행 후 `/tmp/navi_tbt_guard.log`가 512 KiB 이하로 유지되는지 확인
- [ ] `0x08070240`이 매핑되지 않은 환경/다른 바이너리에서 가드 로드 시 크래시 없이 `v24_verified=0`인지 확인
- [ ] SD에 `GCS_SELFTEST` 마커를 넣고 부팅 → `/navi/gcs_selftest_report.txt`의 B2·B5·B6·B11·B13·B10 결과 확인. 마커 없으면 리포트·`/navi` 리마운트 0회 확인
- [ ] SD에 `DISABLE_KEEPALIVE`(또는 `NO_KEEPALIVE`) 마커로 `aplay` 무음 keepalive를 끄고 카페 제보(음악 끊김·안내음성 겹침) 비교 테스트
- [ ] B12 i386 CI: `aa_hud_bridge.c` 컴파일·ABI(`NEEDED=libdl.so.2` 1개, 허용 UND만)·mock/실제 32비트 D-Bus 하네스 통과

## 미출시 — `main` (실차 검증 불필요 분: 안전성·UX·개인정보 마스킹·타 패치 경고)

> **브랜치 분리 원칙**
> - `main`에는 실차/CI 검증 없이 정적으로 확정 가능한 수정만 반영한다.
> - 부팅 훅·워치독 타이밍·32비트 `LD_PRELOAD` 가드처럼 실차 또는 i386 CI 검증이 필요한 항목은 `main`에서 파생된 **`needs-car-test`** 브랜치에만 포함한다. (`needs-car-test`는 `main` 전체를 포함)
> - `needs-car-test`로 분리한 항목: **B1**(`RESET_GCS_WATCHDOG` 1회성 처리), **B2**(워치독 헬스체크에 `AppProjection` 추가), **B5**(35초 미만 반복 시동 워치독 오탐 완화), **B6**(`.boot_fail_count` 쓰기 실패 경고), **B10**(keepalive opt-out 마커), **B11**(`navi_tbt_guard.log` 512 KiB 상한), **B12**(브릿지 공유 상태 락 보호·락 백오프), **B13**(`0x08070240` 읽기 전 `/proc/self/maps` 검사), **`GCS_SELFTEST`**

- **B3 설치 스크립트 MD5 검증 확대 (`installer/install_gcs_v1.sh` + `tools/build_sd_*.py` + `tools/gui_builder.py` + 문서)**: `boot_hook_v1.sh`·`post_boot_v1.sh`도 Step 1·Step 4 MD5 검증 대상에 포함(20 → 22개), 빌더가 렌더된 두 스크립트의 MD5를 주입(빌드 종속 변수 5 → 7개)
- **B4 `installer/install_gcs_v1.sh`**: `rc.sysinit` `mv` 반환값 확인 — 실패 시 에러 로그, `sync`·`remount,ro` 복원 후 `exit 1`; 정상 경로의 `sync`·`remount,ro` 결과도 로그에 기록
- **B7 `installer/install_gcs_v1.sh`**: 락 획득 직후 `trap ... 0`으로 모든 종료 경로에서 `/tmp/dh_gcs_v1_install.lock` 정리(다른 인스턴스의 락은 건드리지 않음)
- **B8 `installer/install_gcs_v1.sh`**: 라이브 업그레이드 시 SD에 `AA_DPI.txt`가 없으면 기존 `$OV/aa_dpi.conf`를 새 스테이징으로 보존
- **B9 `installer/AppUpgrade`**: 설치 실패(exit code ≠ 0) 시 600초 대신 20초만 대기 후 AppUpgrade 해제
- **B14 `installer/install_gcs_v1.sh`**: 설치 로그·헤더의 버전 문구 `Release v1.1` → `Release v1.2.2` 정리
- **자동 회귀 테스트 (`tests/`)**: `test_collect_logs_mask.py`(개인정보 마스킹·zip 수집) 및 `test_builder_render.py`(빌더 설치 스크립트 렌더·22개 MD5 일치 검증) 추가 — `python3 tests/*.py`로 실행
- **개인정보 마스킹 강화 (`tools/collect_logs.py`)**: `--no-sanitize`가 아닐 때 기존 한국 휴대폰 번호에 더해 `RX_0x8006`/`RX_0x8007`의 도로명·목적지·ETA, `RAW_0x8006`/`RAW_0x8007` 원본 hex 페이로드, `RX_MEDIA_META`의 `pl=[...]`/`disp=[...]`(곡명·아티스트), Bluetooth 기기명(`BT_NAME=` 등)·MAC 주소(`XX:XX:XX:XX:XX:XX`)를 마스킹 — 화이트리스트 수집·1 MB 상한·경로 고정 동작은 그대로 유지
- **타 패치 흔적 경고 (`installer/install_gcs_v1.sh`)**: `/etc/rc.d/rc.sysinit`에 `dh_gcs_v1`가 아닌 비순정 훅 흔적이 보이면 설치를 막지 않되(오탐 방지) 로그에 명확한 경고
- **순정내비 비활성화 예방 가이드 (`README.md`, `docs/SAFETY_AND_RECOVERY.md`, `tools/gui_builder.py`)**: 패치 전 DH 순정 맵 최신화 권장 · 타 패치 사용 중이면 순정 원복 후 설치 · 설치 후 순정내비 비활성 시 공식 업데이터 DH 맵을 SD에 꽂기만(업데이트 버튼 X)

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
