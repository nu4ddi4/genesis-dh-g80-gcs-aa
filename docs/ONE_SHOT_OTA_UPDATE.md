# 1회성 순정 부팅 업데이트 (`DISABLE_GCS_ONCE`)

Base: main `2b11298` (v27.1.7). Draft PR 단계이므로 버전은 올리지 않습니다(릴리스 시 별도 범프).

## 왜 필요한가

기존 `DISABLE_GCS`는 **지속형**입니다(수동으로 지우기 전까지 매 부팅 순정, `install_gcs_v1.sh`도 지우지 않음).
이미 패치된 차량에서 순정 화면으로 `[업데이트]`를 눌러야 스테이징할 수 있는데,
`DISABLE_GCS`만으로는 업데이트 뒤에도 다시 순정으로 떠서 SD를 PC에 꽂아 마커를 지워야 했습니다.

대신 **1회성 마커 `DISABLE_GCS_ONCE`**를 추가했습니다. 한 번 순정으로 부팅하면서 마커를 자동 소모(`.done.<pid>`로 rename + `sync`)하므로,
다음 부팅은 자동으로 G80으로 돌아갑니다. 기존 `DISABLE_GCS` 의미와 `UNINSTALL_GCS` 우선순위는 그대로입니다.

## 동작

| 지점 | 동작 |
|---|---|
| `installer/recovery_guard_v1.sh` | `UNINSTALL_GCS` → `DISABLE_GCS` 다음 순서로 `DISABLE_GCS_ONCE`를 검사. 있으면 마커를 원자적으로 소모하고 **딱 한 번** 순정 부팅(오버레이·저널 변경 없음). 소모 실패 시 로그를 남기고 순정 유지(무한 패치 부팅 없음, 카드 손상 없음) |
| `installer/install_gcs_v1.sh` | `/app`이 이미 마운트되어 있으면 아무것도 스테이징하지 않고 `NEEDS_STOCK_REBOOT=1` 출력 후 **exit 10**(일반 실패 rc=1과 구분). `AppUpgrade`/`INSTALL_GCS_V1` 트리거는 보존 |
| `installer/AppUpgrade` | rc=10 + `NEEDS_STOCK_REBOOT=1` 영수증이면 주황(`#FFA726`) X11 배너 `REBOOT TO STOCK FIRST` / `Reboot once, then tap Update again`. 안전 조건(`UNINSTALL_GCS` 없음, 영속 `DISABLE_GCS` 없음, SD rw, `/navi/AppUpgrade`·`/navi/INSTALL_GCS_V1` 영수증 검증, 활성 `/usr_data/dh_gcs_recovery/boot_recovery.sh`가 새 가드 MD5와 `DISABLE_GCS_ONCE` 지원까지 검증)을 모두 만족할 때만 `DISABLE_GCS_ONCE`를 create-only + `sync`로 생성 |
| 구버전 가드(v1.2.3/v27.1.x, MD5 `760e…4e946`) | `install_gcs_v1.sh` Step 5에서 **명시적 allowlist 마이그레이션**(임시 복사 → MD5 → `dash -n` → `sync` → 원자적 `mv -f`, `rc.sysinit` 무변경). 그 전까지 `AppUpgrade`는 1회성 자동 생성을 주장하지 않고 “Old guard: add DISABLE_GCS to SD, reboot, then tap Update” 폴백 안내. 알 수 없는 가드는 기존처럼 엄격 중단 |
| 스테이징 성공 시 | 순정에서 이미 스테이징했으므로 남아 있는 `DISABLE_GCS_ONCE`(예: 구버전 가드가 무시했던 마커)는 `.done.<pid>`로 정리 |

### 차에서의 순서 (PC 마법사 Step 3 요약 · Step 4 체크리스트)

**1. 카드 꽂고 시동 켜기(1회 순정 부팅, 마커 자동 소모) → 2. 업데이트 누르기 → 3. 시동 껐다 켜기(새 G80 부팅)**

- 이미 패치된 SD(`AppUpgrade.installed` / `INSTALL_GCS_V1.done` 등)를 PC 마법사로 업데이트할 때 `UNINSTALL_GCS`가 없으면
  `DISABLE_GCS_ONCE` 생성을 **기본 켜짐(ON)** 으로 제안합니다. 지속형 `DISABLE_GCS`는 기본 켜짐이 아닙니다.
- Step 3 `추가 옵션`에서도 `DISABLE_GCS_ONCE`(1회성) 체크박스로 직접 켜기/끄기(생성/해제)할 수 있고,
  SD 마커 관리에는 `DISABLE_GCS_ONCE`(1회성 · 자동 소모)와 `DISABLE_GCS`(지속형)가 이름·설명으로 구분되어 있습니다.
- 구버전 카드(v27.1.2~v27.1.7)는 `_SD_PRIOR_TEMPLATES`에 해시를 고정해 기존 파일 재사용·충돌 검증을 그대로 지원합니다.

## 안전 불변식

- `UNINSTALL_GCS` > `DISABLE_GCS` > `DISABLE_GCS_ONCE` 우선순위. `DISABLE_GCS`는 여전히 자동 삭제되지 않습니다.
- `DISABLE_GCS_ONCE`는 빈(0바이트) 파일이며 create-only(`set -C`)로 쓰고 절대 덮어쓰지 않습니다.
- 가드 소모는 같은 디렉터리 rename 성공 + `sync` 확인 후에만 진행하며, 실패하면 숨기지 않고 경고 로그를 남깁니다.
- 가드 교체는 검증된 레거시 MD5 allowlist 한 건에 대해서만, temp 복사·해시·문법·sync·원자적 rename 순서로 수행합니다. 그 외 가드는 중단합니다.
- rc=10 경로에서는 `AppUpgrade`·`INSTALL_GCS_V1`을 정리하지 않습니다.

## 검증

- `tests/test_one_shot_ota_update.py`: 가드 1회 소모/다음 부팅 G80 복귀, pending 지연 후 승격, `DISABLE_GCS`·`UNINSTALL_GCS` 우선순위, 소모 실패 안전성, rc=10/영수증/주황 배너/마커 생성/트리거 보존/폴백(구가드·`UNINSTALL_GCS`·영속 `DISABLE_GCS`·읽기전용·영수증 불일치), `/app` 마운트 exit 10, 레거시 가드 allowlist 마이그레이션·미확인 가드 거부·변조 거부, 핀 일치.
- `tests/test_wizard_gui.py`, `tests/test_gui_builder_logic.py`, `tests/test_sd_marker_workflow.py`, `tests/test_install_progress.py`: 기본 ON, Step 3 추가 옵션 토글, SD 마커 관리, 요약/체크리스트, 주황 상태 파싱.
- `sh -n`, `dash -n`, `py_compile`, 전체 단위 테스트 통과. CI 3종(Lint & Unit Tests / i386 Build, ABI Gate & Tests / Windows Frozen Updater Tests)은 PR Checks에서 확인.

## 미검증 (실차)

- **로컬 Xvfb 스크린샷은 캡처하지 못했습니다**: 이 작업 환경에 `xvfb`가 설치되어 있지 않고 패키지 설치가 제한되어 주황 배너의 실제 픽셀 캡처는 생략했습니다. 상태 파싱·렌더러 소스(`'stock'`, `#FFA726`)는 단위 테스트로만 확인했습니다.
- 실차 MeeGo Python 2.x에서의 배너 렌더링, 실제 `/app` 마운트 시 rc=10 전달, 레거시 가드 차량에서의 마이그레이션·폴백 동작, `AppSettings` 업데이트 화면과의 z-order, 물리 SD 전원 차단 내구성은 실차에서 검증되지 않았습니다.
