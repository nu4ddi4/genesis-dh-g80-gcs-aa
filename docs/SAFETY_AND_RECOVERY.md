# 안전장치 및 복구 가이드 (Safety & Recovery)

이 프로젝트는 **벽돌 방지(Zero-Brick)** 를 최우선으로 설계되었습니다. `/boot`, BIOS, MICOM, I-BOX, 순정 `/app`, 순정 `BIN/APPNAVI`는 절대 수정하지 않습니다.

## 1. 3중 안전장치

### Layer 1: 1-Click 완전 삭제 (`UNINSTALL_GCS`)
- SD 카드 최상위에 빈 파일 `UNINSTALL_GCS` (또는 `UNINSTALL_GCS.txt`)를 만들고 재부팅/리셋합니다.
- `boot_hook.sh`가 `/etc/rc.d/rc.sysinit.dh_orig` 원본 백업으로 `/etc/rc.d/rc.sysinit`을 원자적으로 복원(`dash -n` 통과 후 `mv`, 즉시 `ro` 리마운트)하고 `/usr_data/dh_gcs_v1` 전체를 삭제합니다.
- 완료 후 SD 카드에 `UNINSTALL_GCS_DONE.txt`가 생성되고 `UNINSTALL_GCS`는 `UNINSTALL_GCS.done`으로 이름이 바뀝니다.

### Layer 2: 임시 순정 부팅 (`DISABLE_GCS`)
- SD 카드 최상위에 빈 파일 `DISABLE_GCS` (또는 `DISABLE_GCS.txt`)를 만들고 재부팅/리셋합니다.
- `/usr_data/dh_gcs_v1` 데이터를 유지한 채 오버레이만 건너뛰고 **100% 순정 DH**로 부팅됩니다.
- 기존 `v1.0`/`v1.1` 설치 차량을 새 버전으로 업그레이드할 때도 이 스위치를 사용합니다.

### Layer 3: 3-Strike 자동 부팅 루프 방지 (Watchdog)
- `boot_hook.sh`는 부팅 시마다 `/usr_data/dh_gcs_v1/.boot_phase`(이전 부팅이 어디까지 갔는지: `boot`/`alive`/`ok`/`fail`)를 확인한 뒤 `.boot_fail_count`를 갱신합니다. +35초 헬스체크까지 가지 못한 채 시동이 꺼진 `alive` 부팅은 실패로 세지 않고, +35초 헬스체크에 실패(`fail`)했거나 `post_boot.sh`가 시작되지 않은(`boot`) 부팅만 1회 실패로 카운트합니다.
- `post_boot.sh`는 시작 직후 `.boot_phase=alive`를 기록하고, 부팅 후 +35초 시점에 `UIStateManagerDaemon`, `dhavn_wm`, `AppProjection`(실제 실행 파일 `.real/AppProjection`인지 확인, `readlink` 불가 시 `pidof` 폴백)이 정상 실행 중인지 확인해 정상이면 카운터를 `0`으로 리셋(`.boot_phase=ok`), 실패하면 `.boot_phase=fail`을 기록합니다.
- 만약 3회 연속 정상 부팅에 실패하면 **4번째 부팅부터 자동으로 오버레이를 건너뛰고 순정 DH로 부팅**합니다.
- `.boot_fail_count` 쓰기가 실패하면(예: `/usr_data` 가득 참) `klog` 경고와 함께 `/tmp/dh_gcs_v1_counter_write_failed`를 기록합니다.
- 원인 해결 후 SD 카드 최상위에 빈 파일 `RESET_GCS_WATCHDOG`를 넣고 재부팅하면 카운터가 다시 `0`으로 초기화되고, 마커는 `.done`으로 개명되어 1회만 동작합니다.

## 2. 기존 `v1.0` / `v1.1` → 신규 버전 업그레이드 주의사항

- G80 GCS(`DHPE`) UI 안에서는 `AppSettings_v11`이 순정 DH `E:\.lge.upgrade.xml` (`DH.KOR.SOP.10.065`)을 무시합니다.
- 따라서 업그레이드할 때는 **반드시** SD 카드 최상위에 `INSTALL_GCS_V1` + `DISABLE_GCS`를 함께 두고 1회 리셋해 순정 DH로 부팅한 뒤 `[업데이트]` 버튼을 눌러야 합니다.
- `install_gcs_v1.sh`는 재부팅 직전에 `DISABLE_GCS`를 자동으로 `DISABLE_GCS.done`으로 바꾸므로, 다음 부팅에서 즉시 최신 영구 오버레이로 부팅됩니다.

## 3. 설치 시 안전 검증 절차 (`install_gcs_v1.sh`)
1. **Step 0**: `/usr_data` 여유 공간 검사 (콜드 재설치 시 기존 `dh_gcs_v1` 회수 가능 용량 포함 최소 1.2 GB 확보)
2. **Step 1**: 시스템 변경 **전** 22개 페이로드 전체 MD5 검증 (`boot_hook_v1.sh`·`post_boot_v1.sh` 포함, 1개라도 실패 시 즉시 중단)
3. **Step 2**: 격리 폴더(`/usr_data/dh_gcs_v1` 또는 실행 중 업데이트 시 `${OV}_new`)에 스테이징
4. **Step 3**: 스테이징된 바이너리/설정 17개 항목 MD5 재검증
5. **Step 4**: `boot_hook.sh`, `post_boot.sh` MD5 재검증 + `AppProjection` 래퍼, `AppNavi.wrap`에 `/bin/dash -n` 문법 검사
6. **Step 5**: `/etc/rc.d/rc.sysinit`을 `.dh_orig`로 원본 백업(MD5 일치 확인) → 후보 파일 `dash -n` 검사 → 원자적 `mv`(반환값 확인, 실패 시 `remount,ro` 후 즉시 중단) → `sync`·`remount,ro` 결과 로그 → 즉시 `mount -o remount,ro /`

### 타 패치 흔적 경고 및 순정내비 비활성화 예방
- `install_gcs_v1.sh`는 Step 5에서 `/etc/rc.d/rc.sysinit`을 검사해 `dh_gcs_v1`가 아닌 **비순정 훅 흔적**(다른 DH 패치가 남긴 `/usr_data`·`/navi` 등의 스크립트/바인드 흔적)이 보이면 설치를 막지 않되 로그(`proj_logs/install_v1_report.txt`)에 명확한 경고를 남깁니다. (오탐 방지를 위해 경고만 하고 중단하지 않음)
- **패치 전 DH 순정 맵 최신화 권장**: 설치 전에 현대자동차 공식 내비게이션 업데이터로 DH 순정 맵/펌웨어를 최신 상태로 맞춰 두세요.
- **타 패치 사용 중이면 순정 원복 후 설치**: 다른 패치가 남아 있으면 내비게이션 비활성 등 충돌이 생길 수 있으니 `UNINSTALL_GCS` 또는 순정 펌웨어로 원복한 뒤 설치하세요.
- **설치 후 순정내비가 비활성된 경우**: 공식 업데이터 DH 맵을 SD 카드에 **꽂기만** 하세요. (**업데이트 버튼 X** — 버튼을 누르면 불필요한 재업데이트가 진행됩니다.)

## 4. 콜드부팅 및 주행 진단 로그 수집 (`GCS_DIAG`)
평소 주행 중에는 SD 카드 수명 보호를 위해 로그를 SD 카드에 쓰지 않습니다(`ro` 유지). 버그를 재현할 때만 SD 카드 최상위에 빈 파일 `GCS_DIAG`를 넣고 주행하면:
1. 부팅 후 약 +35초 시점에 `proj_logs/v1_cold_boot_diag.txt` 저장:
   - Watchdog 카운터, `/etc/version.txt`, 활성 `AA_DPI` 설정, `FreezeFB`, 바인드 마운트, 프로세스 우선순위(`ni`)
   - `.real/AppProjection`, `libaa_hud_bridge.so`, `libnavi_tbt_guard.so`, `navi_real/AppNavi` MD5 및 로그 앞 25줄
2. 이후 **30초마다(최대 20분)** 변경분이 있거나 2분마다 `proj_logs/live_diag/`에 자동 백업 후 즉시 `ro` 리마운트:
   - `aa_hud_bridge.log` (최대 256 KB), `navi_tbt_guard.log` (최대 128 KB), `dmesg_tail.txt`, `system_filtered.log`, `state.txt`
3. PC에서 `GenesisDH_Builder.exe`의 **`[버그 로그 묶기 (.zip)]`** 버튼으로 `bug_report_*.zip` 생성 후 [GitHub Issues](https://github.com/emrdole-kr/genesis-dh-g80-gcs-aa/issues/new/choose)에 첨부하세요. *(전화번호·도로명/목적지·곡명/아티스트·Bluetooth 기기명/MAC 주소 자동 마스킹, 문제 해결 후 `GCS_DIAG` 파일을 삭제하면 SD 쓰기 중단)*

### 4-1. 실차 셀프테스트 리포트 (`GCS_SELFTEST`)
- SD 카드 최상위에 빈 파일 `GCS_SELFTEST`(또는 `GCS_SELFTEST.txt`/소문자 변형)를 넣고 부팅하면 +35초 헬스체크 직후 `/navi/gcs_selftest_report.txt`가 생성됩니다.
- 리포트는 B2(프로세스/AP_MODE) · B5(`.boot_phase`/`.boot_fail_count`) · B6(`df -k /usr_data`·쓰기 실패 마커) · B11(가드 로그 512 KiB 상한) · B13(`0x08070240` 매핑)을 `[PASS]/[WARN]/[FAIL]/[INFO]`로 보여주며, B10 keepalive 상태와 B1(`RESET_GCS_WATCHDOG`) 수동 1회 확인 안내를 함께 표시합니다.
- 마커가 없으면 SD에 아무것도 쓰지 않고, 리포트 쓰기·리마운트가 실패해도 부팅/워치독은 정상 진행합니다. 확인 후 마커를 삭제하세요.
- 오디오 keepalive 비교 테스트: SD에 `DISABLE_KEEPALIVE`(또는 `NO_KEEPALIVE`) 파일을 두면 `aplay` 무음 keepalive만 건너뛰고(마커 없을 때는 기존과 동일), 확인 후 삭제하면 다음 부팅부터 원래대로 켜집니다.

## 5. 콜드부팅 블루링크 로고가 유지되는 이유
실차 진단(`v1_cold_boot_diag.txt`) 결과, Xorg 초기화 완료 직후 41ms 만에 주의문 화면(`EVT_AGREE_SHOW_OSD`)이 표시됩니다. 부팅 초기(0~21초)의 블루링크 로고는 **2014 DH SPI Flash BIOS**에 구워져 있으며(`Quickboot=1` + `SeamlessModeset=1`), Zero-Brick 원칙상 BIOS 영역을 건드리지 않기 위해 의도적으로 유지합니다.
`dh18my_logo_connected.png` 로고는 `AppStandBy`(예: AV 전원 OFF 대기화면 등)에서 사용됩니다.
