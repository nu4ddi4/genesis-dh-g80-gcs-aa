# 아키텍처 (Architecture)

> v1.2.3 기준의 역사적 구조입니다. 복구 개발판에서는 독립 관리자 및 스테이징·롤백을 추가합니다. 현재 개발 목표는 [RECOVERY_GOAL](RECOVERY_GOAL.md)을 참조하세요.

이 문서는 **Genesis DH (DIS 2.0)** 환경에서 순정 파티션을 손상시키지 않고 **2018 G80 GCS UI**, **Android Auto**, **HUD/클러스터 TBT**, **클러스터 iPod 미디어**를 영구 구동하는 구조를 설명합니다.

## 1. 격리 오버레이 & 가역적 1줄 부팅 훅

```text
[부팅 시작]
  └── /etc/rc.d/rc.sysinit  (원본 백업: /etc/rc.d/rc.sysinit.dh_orig)
        └── [ -x /usr_data/dh_gcs_v1/boot_hook.sh ] && /usr_data/dh_gcs_v1/boot_hook.sh
              ├── 0. 원자적 업데이트 스왑 (_new -> dh_gcs_v1)
              ├── 1. UNINSTALL_GCS 감지 시 원본 복원 & 완전 삭제
              ├── 2. DISABLE_GCS 감지 시 오버레이 생략 (순정 DH 부팅)
              ├── 3. 3-Strike Watchdog (.boot_fail_count >= 3 시 순정 DH 부팅)
              ├── 4. /tmp 교차 프로세스 상태 파일 초기화
              ├── 5. mount --bind 오버레이 적용:
              │      /usr_data/dh_gcs_v1/app          -> /app
              │      /usr_data/dh_gcs_v1/usr_sbin/dhavn_wm -> /usr/sbin/dhavn_wm
              │      /usr_data/dh_gcs_v1/qt4_imports  -> /usr/lib/qt4/imports
              │      /usr_data/dh_gcs_v1/g80_src/etc/{version.txt,asound.conf,nsswitch.conf,.lge.upgrade.xml}
              │      /usr_data/dh_gcs_v1/g80_src/etc/xorg.conf.gcs (FreezeFB=0) -> xorg.conf
              │      (AppSettings QML에 aa_vol.conf 저장값 주입)
              └── 6. 비동기 post_boot.sh 실행 (mdnsd, ALSA softvol 워밍업 & 실시간 볼륨 동기화,
                     ALSA keepalive, renice -5 균등 우선순위, +35s 헬스체크 & Watchdog 리셋, 선택적 GCS_DIAG)
```

- 순정 `/app`, `/usr`, `/lib`, `/boot`, BIOS, MICOM, I-BOX, SD 카드 내 순정 `BIN/APPNAVI`는 **절대 덮어쓰지 않습니다**.
- `AppProjection`과 `AppNavi`는 원래 바이너리를 `.real/AppProjection`, `navi_real/AppNavi`라는 **정확한 파일명**으로 배치해 `pidof` 및 `/proc/$pid/comm` 호환성을 유지하고, 얇은 쉘 래퍼가 `LD_PRELOAD`를 주입합니다.

## 2. 오픈소스 네이티브 C 브릿지 (`src/hud_bridge/`)

두 라이브러리는 모두 2014 DH의 구형 환경(**Linux 2.6.37 i386, `GLIBC 2.4`**)에서 완벽히 동작하도록 엄격한 ABI 제약을 준수합니다.

- 컴파일 옵션: `-m32 -march=i686 -shared -fPIC -nostdlib -fno-stack-protector`
- 외부 의존성: **`NEEDED` 정확히 1개 (`libdl.so.2`)**
- 허용 `UND` 심볼: **`dlsym@GLIBC_2.0`, `dlopen@GLIBC_2.1`** 만 허용 (64비트 나눗셈 helper `__udivdi3` 등 금지)

### 2.1 `libaa_hud_bridge.so` (`AppProjection`에 `LD_PRELOAD`)
- **내비게이션 TBT 브릿지**
  - `liblinux-head-unit.so` / `GalReceiver` 콜백을 후킹하여 턴바이턴 방향, 거리, 도로명, 남은 시간/거리, 도착 예정 시간을 CAN-TP/D-Bus 경로로 계기판과 HUD에 전송합니다.
  - `/tmp/aa_nav_active`, `/tmp/oem_compass`, `/tmp/oem_searching` 상태 파일로 순정 내비게이션과 자동 공존합니다.
  - `0x490` 인터셉트 및 `0x485` 통과 규칙은 실제 32비트 `libdbus-1.so.3` (`DBUS_FATAL_WARNINGS=1`) 테스트로 검증됩니다.
- **세션 종료/화면 이탈 구분 (`v48`)**
  - `CAndroidAutoInterface::stopProjection()`은 홈/지도/후방카메라 등 AA 화면 이탈 시에도 `hideProjection()`만 호출하므로 후킹에서 제외했습니다.
  - 실제 세션 종료 경로인 `deinitProjection()`, `CAndroidAutoMain::shutdown()`, `GalReceiver::shutdown()`만 후킹하여 화면 전환 시 HUD/미디어/트랙 번호가 지워지지 않고, IGN OFF/케이블 분리 시에만 깔끔하게 초기화됩니다.
- **Android Auto DPI 조절 (`v49`)**
  - `VideoSink::addSupportedConfiguration(int, int, int, int, int)`를 후킹해 `/tmp/aa_dpi_override.txt`, `/navi/AA_DPI.txt`, `/usr_data/dh_gcs_v1/aa_dpi.conf` 순서로 `100`~`260` 범위 값을 읽어 `density` 인자를 덮어씁니다. (미설정 또는 범위 외 값은 `liblinux-head-unit_v21.so` 패치 기본값 `190` 유지; 순정 값은 `240`)
- **미디어 → 계기판 iPod 모드**
  - `곡명 - 아티스트` 조합, 실시간 재생 위치 동기화, 트랙 히스토리/이전곡 지원
  - 클러스터 ROM 폰트에서 지원되는 BMP 기호(`×`, `♡`, `˚`, `ö`, `ü`, `「」` 등) 허용, 미지원 CJK/일본어/이모지가 포함된 필드는 제외, 모두 제외되면 `Android Auto 미디어` 표시
  - 실측 클러스터 폭(`440px = 220` 단위) 기반 비례 글자폭 테이블과 마키 스크롤 임계값(`MARQUEE_FIT_WIDTH=214U`, `MARQUEE_END_WIDTH=186U`) 적용

### 2.2 `libnavi_tbt_guard.so` (`AppNavi`에 `LD_PRELOAD`)
- Android Auto 길안내 활성 중(`/tmp/aa_nav_active == 1`) 순정 내비게이션의 중복 TBT(`0x49B`) 프레임을 드롭하고, 제한속도/카메라/과속방지턱 등 도로 정보(`0x483`)는 통과시킵니다.
- 순정 내비게이션의 경로 탐색/안내 전환 시 즉시 제어권을 순정 내비게이션에 반환합니다.

## 3. 선언형 바이너리/설정 패치 (`patches/`)

모든 OEM 바이너리 패치는 저장소에 바이너리를 포함하지 않고 **오프셋 + 원본 바이트(hex) + 패치 바이트(hex) + SHA256/MD5 검증 해시**만 기록한 `patches/binary_patches.json`으로 관리합니다(13개 ELF 총 **2,219 바이트** 변경).

| 파일 | 역할 요약 |
| :--- | :--- |
| `UIStateManagerDaemon_v30` | `DH18MY`(`BDVer=5`) 강제, CarPlay/AA 활성화, CPU/WDT, 오디오/클러스터 라우팅, `CheckUpgradeVersion` 우회(부팅 자동 업데이트 팝업 차단 `0x080f6cde`/`0x0817ad71`), `/app/bin/AppNavi` 리다이렉트 |
| `AppProjection_v28` | 폰 프로젝션 실행, 미디어 자동재생/OSD/오디오 포커스 안정화 |
| `APPNAVI_v25` | 순정 내비게이션 호환성, 프레임 페이싱, HUD/클러스터 공존, `DH18MY` 고속도로 안전구간 자동감속(SCC) 트리거 복구 (`0x080ce14c`) |
| `dhavn_wm_v18` | GCS 상태바/OSD (`hw_type=5`), DH 드라이브 모드 팝업 복원 + G80 텍스트 색 |
| `AppSettings_v11` | 사운드 프리즈 수정 + `DH18MY` GCS 설정 UI |
| `AppHomeMenu_v11` | CarPlay/AA 홈 메뉴 + `DH18MY` GCS UI |
| `AppBtPhone_v11` | `DH18MY` GCS 블루투스 전화 |
| `AppStandBy_v11` | `DH18MY` / `evv=2` GCS 대기화면 로고 및 시계 |
| `libqmlstatusbarplugin_v13.so` | GCS 상태바 QML 플러그인 호환성 |
| `liblinux-head-unit_v21.so` | AA 헤드유닛 오디오/미디어/포커스/연결 해제 안정화 |
| `libAAPMediaFramework_v21.so` | AA 미디어 프레임워크 자동재생/일시정지/알림 수정 |
| `libiPodController_v6.so` | iPod 컨트롤러 호환성 수정 |
| `librpmclient_v18.so` | 교차 프로세스 볼륨 라벨/믹서 상태 중재 (`/tmp/.dh_pm`, `.dh_m0`, `.dh_m1`) 및 내비 안내 효과음 모드(`0x70`/`0x71`) 패스스루 |
| `asound_v27.conf` | `main_mixer`/`tts_mixer` `ipc_perm 0666`, AA/CarPlay ALSA `softvol` (`AA_Media`/`CP_Media` -21..0 dB, `AA_Guidance`/`CP_Navi`/`CP_Voice`/`CP_Phone` -4..+14 dB, 0..45단계) + `boot_hook_v1.sh` QML 표시값 유지 + `post_boot_v1.sh` 실시간 `amixer` 동기화 |
| `g80_18_upgrade.xml` | 공식 2018 G80 `.lge.upgrade.xml` (무수정 복사) |

## 4. 무결성 및 결정론적 빌드

PC 빌더(`tools/build_sd_package.py`)는:
- `AppUpgrade` 내부 Qt 리소스 `:decrypt/genesis.keystore`와 `essentials` 내부 `DecryptToPIPE`를 사용자 본인의 공식 펌웨어에서 추출합니다.
- 모든 `debugfs` 추출 결과에 대해 결정론적 POSIX GNU tar (`uid=0`, `gid=0`, `mtime=1700000000`, 정렬된 멤버)를 생성합니다.
- `installer/install_gcs_v1.sh`의 7개 빌드 종속 MD5 변수만 갱신하고, 설치 시 차량에서 **22/22 전체 MD5 검증** 후 한 개라도 불일치하면 시스템 변경 없이 즉시 중단합니다.
