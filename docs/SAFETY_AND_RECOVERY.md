# 복구 안정화 개발판 안내

**아직 실차 설치 권장 릴리스가 아닙니다.** [RECOVERY_GOAL](RECOVERY_GOAL.md)에
구현 범위, 실패 모드, 종료 기준과 미검증 내용을 기록했습니다.

| 상태 또는 SD 마커 | 복구 관리자 동작 |
|---|---|
| DISABLE_GCS | 후보 교체보다 우선하여 순정 부팅. 기존 정상본·후보본은 변경하지 않음 |
| DISABLE_GCS_ONCE | `DISABLE_GCS` 다음 순위. 마커를 원자적으로 소모(`.done.<pid>` + `sync`)하고 딱 한 번만 순정 부팅. 다음 부팅은 자동으로 G80 복귀 |
| UNINSTALL_GCS | 별도 보관한 순정 startup 파일의 해시·문법 검사 후 복원·재검증. 개발판에서는 백업 및 복구 파일/오버레이 보존 |
| RESET_GCS_WATCHDOG | SD 마커를 먼저 한번만 소비하고 검증 가능한 활성본/후보본에 한해 hold 해제 |
| 검증 실패 | 새 후보를 활성화하지 않거나 검증된 이전본/순정으로 폴백. 손상본은 검사할 수 있도록 보존 |
| 업데이트 중 전원 상실 | 독립 관리자에서 pending 상태를 검사해 이전본 또는 순정으로 폴백 |
| 필수 bind-mount 실패 | 이번 시작에 만든 마운트만 역순 해제. 해제 실패 가능성은 별도 로그; 정상 주행으로 간주하지 않음 |
| 부팅 실패 누적 | 기록 오류·3회 실패 시 검증된 이전본 또는 순정 선택 |

## 일반적인 변경 원칙

- 개발판은 23개 페이로드와 별도 복구 스크립트 해시를 확인한 후 현재 버전과
  독립된 후보 디렉터리에 스테이징합니다. 현재 활성본을 지우지 않습니다.
- 일반 업데이트가 복구 관리자 자체를 변경하는 것을 금지합니다.
- 항상 순정 상태에서 스테이징하고 결과를 확인한 이후 정차 상태에서 재시작합니다.
- 공장 원본 시작 파일은 복구된 것으로 검증될 때까지 절대로 삭제하지 않습니다.
- 주행 중 주기적인 SD remount/로그 쓰기는 제거했습니다. GCS_DIAG는 명시적으로
  요청한 부팅 스냅샷만 기록합니다. 공유 로그에는 개인정보가 남을 수 있습니다.

### 복구의 한계

원본 루트 파일을 최초 수정하는 시점의 전원 유실 또는 물리 저장장치 고장은
이 관리자가 실행되기도 전에 장애가 발생할 수 있습니다. 파일시스템 모의 시험 통과가
실제 차량의 저장장치 내구성을 보장하지 않습니다. 공식 정비 경로가 필요할 수 있습니다.
순정 기능과 운행 안전 관련 검증을 완료하기 전까지 실차 적용하지 마세요.


## 이전 버전 역사적 안내

아래 내용은 v1.2.3 감사 기준의 과거 설계 설명으로, 복구 개발판 동작과 다를 수 있습니다.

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
- `boot_hook.sh`는 부팅 시마다 `/usr_data/dh_gcs_v1/.boot_fail_count`를 1 증가시킵니다.
- `post_boot.sh`가 부팅 후 +35초 시점에 `UIStateManagerDaemon`, `dhavn_wm`, `AppProjection`(실제 실행 파일 `.real/AppProjection`)이 정상 실행 중인지 확인하고, 정상이면 카운터를 `0`으로 리셋합니다.
- 만약 3회 연속 정상 부팅에 실패하면 **4번째 부팅부터 자동으로 오버레이를 건너뛰고 순정 DH로 부팅**합니다.
- 원인 해결 후 SD 카드 최상위에 빈 파일 `RESET_GCS_WATCHDOG`를 넣고 재부팅하면 카운터가 다시 `0`으로 초기화됩니다.

## 2. 기존 `v1.0` / `v1.1` → 신규 버전 업그레이드 주의사항

- G80 GCS(`DHPE`) UI 안에서는 `AppSettings_v11`이 순정 DH `E:\.lge.upgrade.xml` (`DH.KOR.SOP.10.065`)을 무시합니다.
- 따라서 업그레이드할 때는 **반드시** SD 카드 최상위에 `INSTALL_GCS_V1` + `DISABLE_GCS`를 함께 두고 1회 리셋해 순정 DH로 부팅한 뒤 `[업데이트]` 버튼을 눌러야 합니다.
- 설치기는 `DISABLE_GCS`를 자동으로 변경하지 않습니다. 검증 결과를 확인한 뒤 정차 상태에서 다음 시험 부팅을 준비하세요.


### SD 자동 판별 및 설치·복원 후 정리
- SD 최상위에 MAP 또는 DATA 디렉터리가 있으면 순정 지도 SD로 판별합니다. 둘 다 없거나 빈 KEEP_INSTALLER 마커가 있으면 업데이트 전용 SD로 취급하고 설치 파일을 재사용할 수 있도록 보존합니다.
- 지도 SD에는 패치 파일을 복사하기 전에 **원래 순정 AppUpgrade가 있으면 AppUpgrade.stock.bak으로 복사해 보존**하세요. 기존 백업은 절대 덮어쓰지 마세요. 원본을 이미 덮어쓴 경우에는 원본을 임의로 추측하거나 복원할 수 없습니다.
- 검증된 스테이징 성공 후에만(실행 코드 0, 이번 실행의 STAGING_VERIFIED=1 영수증, 패키지 AppUpgrade 해시 일치) 지도 SD 최상위의 AppUpgrade를 AppUpgrade.installed, INSTALL_GCS_V1을 INSTALL_GCS_V1.done으로 변경합니다. 성공 영수증은 스테이징만 의미하며 실차 부팅 성공을 보증하지 않습니다. 업데이트 전용 SD는 그대로 남깁니다.
- 실패, 원본 식별 불가, 이름 충돌 시 임의 덮어쓰기·삭제하지 않습니다. 각 rename은 원자적이지만 FAT의 두 파일 전체가 하나의 원자적 연산은 아닙니다. 전원 차단 등 부분 이동이 발생하면 보존된 이름과 로그부터 확인하세요.
- 기존 읽기 전용 SD는 필요한 동안만 쓰기 가능 상태로 변경하고 결과를 기록·동기화한 뒤 읽기 전용으로 돌립니다. 원래 쓰기 가능한 SD는 마운트 상태를 변경하지 않습니다. 복구 및 진단 마커 동작은 그대로 유지합니다.
- UNINSTALL_GCS는 순정 시작 파일을 검증·복원하고 내부 결과를 동기화한 뒤에만 지도 SD의 확인된 패치 산출물을 루트에서 분리하여 .dh_gcs_uninstalled.<PID> 폴더에 백업 보존합니다(삭제하지 않음). 지도·.ver·순정 파일·복구 마커는 변경하지 않으며 미확인 파일, 기존 순정 AppUpgrade와 백업은 임의로 삭제하지 않습니다. 복원은 지원 DH 차종에서 검증한 순정 AppUpgrade의 SHA-256과 일치하는 AppUpgrade.stock.bak만 대상으로 하며, 기존 순정 또는 미확인 AppUpgrade를 덮어쓰지 않습니다. 백업이 없는 경우 원래 순정 AppUpgrade가 있었는지 알 수 없으므로 재구성하지 않습니다. 미확인/변경된 구성·가이드 파일과 진단 로그는 보존합니다. 복원 중 물리 정전은 여러 rename을 하나의 원자 연산으로 만들 수 없으므로 보존 폴더를 확인해 PC에서 정리하세요.
- 복구 가드는 독립된 불변 구성 요소입니다. 기존 버전의 가드가 차량에 설치된 경우 새 가드를 자동 덮어쓰지 않습니다. 기존 가드로 순정 복원을 검증한 뒤 별도로 검토한 마이그레이션이 필요합니다. 실차/물리 SD 정전 검증 전 개발판입니다.

## 3. 설치 시 안전 검증 절차 (`install_gcs_v1.sh`)
1. **Step 0**: `/usr_data` 여유 공간 검사 (콜드 재설치 시 기존 `dh_gcs_v1` 회수 가능 용량 포함 최소 1.2 GB 확보)
2. **Step 1**: 시스템 변경 **전** 22개 페이로드(boot_hook_v1.sh·post_boot_v1.sh 포함) 전체 MD5 검증 (1개라도 실패 시 즉시 중단)
3. **Step 2**: 격리 폴더(`/usr_data/dh_gcs_v1` 또는 실행 중 업데이트 시 `${OV}_new`)에 스테이징
4. **Step 3**: 스테이징된 바이너리/설정 17개 항목 MD5 재검증
5. **Step 4**: `boot_hook.sh`, `post_boot.sh`, `AppProjection` 래퍼, `AppNavi.wrap`에 `/bin/dash -n` 문법 검사
6. **Step 5**: `/etc/rc.d/rc.sysinit`을 `.dh_orig`로 원본 백업(MD5 일치 확인) → 후보 파일 `dash -n` 검사 → 원자적 `mv` → 즉시 `mount -o remount,ro /`

## 4. 콜드부팅 및 주행 진단 로그 수집 (`GCS_DIAG`)
평소 주행 중에는 SD 카드 수명 보호를 위해 로그를 SD 카드에 쓰지 않습니다(`ro` 유지). 버그를 재현할 때만 SD 카드 최상위에 빈 파일 `GCS_DIAG`를 넣고 주행하면:
1. 부팅 후 약 +35초 시점에 `proj_logs/v1_cold_boot_diag.txt` 저장:
   - Watchdog 카운터, `/etc/version.txt`, 활성 `AA_DPI` 설정, `FreezeFB`, 바인드 마운트, 프로세스 우선순위(`ni`)
   - `.real/AppProjection`, `libaa_hud_bridge.so`, `libnavi_tbt_guard.so`, `navi_real/AppNavi` MD5 및 로그 앞 25줄
2. 이후 **30초마다(최대 20분)** 변경분이 있거나 2분마다 `proj_logs/live_diag/`에 자동 백업 후 즉시 `ro` 리마운트:
   - `aa_hud_bridge.log` (최대 256 KB), `navi_tbt_guard.log` (최대 128 KB), `dmesg_tail.txt`, `system_filtered.log`, `state.txt`
3. PC에서 `GenesisDH_Builder.exe`의 **`[버그 로그 묶기 (.zip)]`** 버튼으로 `bug_report_*.zip` 생성 후 [GitHub Issues](https://github.com/emrdole-kr/genesis-dh-g80-gcs-aa/issues/new/choose)에 첨부하세요. *(전화번호 자동 마스킹, 문제 해결 후 `GCS_DIAG` 파일을 삭제하면 SD 쓰기 중단)*

## 5. 콜드부팅 블루링크 로고가 유지되는 이유
실차 진단(`v1_cold_boot_diag.txt`) 결과, Xorg 초기화 완료 직후 41ms 만에 주의문 화면(`EVT_AGREE_SHOW_OSD`)이 표시됩니다. 부팅 초기(0~21초)의 블루링크 로고는 **2014 DH SPI Flash BIOS**에 구워져 있으며(`Quickboot=1` + `SeamlessModeset=1`), Zero-Brick 원칙상 BIOS 영역을 건드리지 않기 위해 의도적으로 유지합니다.
`dh18my_logo_connected.png` 로고는 `AppStandBy`(예: AV 전원 OFF 대기화면 등)에서 사용됩니다.
