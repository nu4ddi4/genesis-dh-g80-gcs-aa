# genesis-dh-g80-gcs-aa

**2014–2015 Genesis DH (DIS 2.0) → 2018 G80 GCS UI + Android Auto + Cluster/HUD TBT + Cluster iPod Media**

Open-source, **DMCA-safe** persistent overlay installer, native C HUD/cluster bridge, declarative binary patch manifest, and 1-click PC SD-card package builder.

> **중요 (DMCA-Safe 배포 원칙)**  
> 이 저장소에는 현대자동차/제네시스/LG전자의 펌웨어, 실행 파일, 라이브러리, PDF 전자매뉴얼, 암호화 키(`.keystore`)가 **단 하나도 포함되어 있지 않습니다**.  
> 모든 사용자는 현대자동차 공식 **내비게이션 업데이터**에서 자신의 차량용 공식 업데이트 파일을 직접 다운로드한 뒤, 이 저장소의 PC 빌더(`tools/build_sd_package.*`)를 실행해 SD 카드 패키지를 생성합니다.

---

> **복구 안정화 개발 브랜치:** 실차 설치 권장 상태가 아닙니다. [개발 목표와 수용 기준](docs/RECOVERY_GOAL.md)을 먼저 읽으세요.

## 주요 기능 (Release `v1.2.3`)

- **Windows 1-Click GUI 빌더 (`GenesisDH_Builder.exe` — WSL/터미널 불필요)**
  - 순수 Python 기반 LGU RSA+AES 복호화 + Partclone v1 + 읽기 전용 Ext4 파서 (`tools/native_extractor.py`)
  - **임시 3.2 GB 이미지 미생성**, **WSL·Linux·관리자 권한 불필요**, 약 **20초** 만에 23/23 MD5 검증 SD 카드 패키지 생성
  - GitHub Actions CI가 오픈소스 MIT 브리지 2개와 GenesisDH_Builder.exe를 자동 빌드·테스트합니다. 새 릴리스는 브리지를 내장한 EXE와 수동 다운로드 무결성 검사용 SHA256SUMS.txt만 게시합니다.
- **Android Auto 화면 크기(DPI) 조절 (`v49` 신기능)**
  - `VideoSink::addSupportedConfiguration` 런타임 후킹으로 **100~260 DPI** 자유 조절 (`190`: 패치 기본값·추천, `240`: 순정 기본값, `160`: Coolwalk 넓은 분할화면)
  - GUI에서 프리셋 선택 가능, **설치 후에도 SD 카드 최상위 `AA_DPI.txt` 숫자만 바꾸면 재설치 없이 즉시 반영**
- **G80 2018 GCS (`DHPE.KOR.SOP.03.057`) UI 이식**
  - 홈 메뉴, 설정, 블루투스 전화, 대기화면(GCS 로고), 상단 상태바, G80 2018 전자매뉴얼
  - 드라이브 모드 변경 팝업은 DH 순정 차량 그래픽 유지 + G80 텍스트 색상 적용
- **Android Auto (폰 프로젝션) 활성화 및 안정화**
  - 오디오·음량 연동 (`asound_v27.conf` ALSA `softvol` AA/CarPlay 음량 균형 + 사운드 설정 슬라이더 실시간 연동·표시값 유지, 무음 keepalive로 연결 잡음 억제)
  - 볼륨 라벨 정합화 및 내비게이션 `안내 효과음`(`0x70`/`0x71`) 정상 조절 (`librpmclient_v18.so`)
  - 순정 내비 SD 카드 오류 근본 해결 (`libnavi_tbt_guard.so` v49) & `v1.2.3+` `DISABLE_GCS` 없는 업데이트 및 부팅 자동 업데이트 팝업 차단 (`UIStateManagerDaemon_v30`)
  - 고속도로 안전구간 자동감속(SCC) 트리거 복구 (`APPNAVI_v25`), 2015 DH CarPlay 홈 아이콘/라이브러리 호환성 개선 & `mdnsd` CPU 스핀 루프 제거
  - 반응속도 개선 (포그라운드 균등 우선순위 `-5`), 자동재생/일시정지 및 곡 변경 알림 안정화
  - 룸미러 버튼, 내비게이션 프레임 유지, USB/SD 분리 안정성 패치
- **Android Auto 길안내 → 계기판 / HUD TBT 연동 (`libaa_hud_bridge.so` + `libnavi_tbt_guard.so`)**
  - 카카오내비, 네이버지도 등 주요 내비 앱 HUD/계기판 턴바이턴, 도로명, 남은 거리/시간, 도착 예정 시간 연동
  - 순정 내비게이션과 자동 공존 (경로 탐색중 표시, 제한속도/단속카메라/과속방지턱 표시 유지)
  - 시동 OFF(ACC-off) / 재연결 / AA 화면 이탈 구분 처리 (`deinitProjection`, `CAndroidAutoMain::shutdown`, `GalReceiver::shutdown` 후킹으로 화면 전환 시 정보 유지)
- **Android Auto 미디어 → 계기판 iPod 모드 연동**
  - `곡명 - 아티스트`, 실시간 재생 위치 동기화, 트랙 히스토리/이전곡 지원
  - 계기판 지원 BMP 기호(`×`, `♡`, `˚` 등) 허용, 미지원 문자 포함 필드 제외 및 모두 제외 시 `Android Auto 미디어` 표시
  - 계기판 실측 비례 글자폭 기반 마키 스크롤 (`214 / 186`)
- **영구 설치 & 다중 복구 안전장치 (복구 불능 제로 보장 아님)**
  - `/boot`, BIOS, MICOM, I-BOX, 순정 `/app`, 순정 `BIN/APPNAVI` **무수정**
  - `/usr_data/dh_gcs_v1` 격리 오버레이 + `/etc/rc.d/rc.sysinit` 가역적 1줄 훅 (`.dh_orig` 원본 백업)
  - 검증된 순정 시작 파일 복원(`UNINSTALL_GCS`, 복구 자료 보존), 임시 순정 부팅(`DISABLE_GCS`), 3회 실패 자동 복구(Watchdog)

---

## 지원 대상

- **대상 차량**: 2014–2015 Genesis DH (DIS 2.0, `HW 0x0a` / `0x0b`, Linux 2.6.37 i386, `GLIBC 2.4`)
- **필요한 공식 펌웨어 (사용자 직접 다운로드)**:
  - **2018 G80 (`GENESIS_G80_2018_DIS_GCS`)** — 현대자동차 내비게이션 업데이터 공식 배포본
  - *(설치 시 차량의 기존 DH 순정 SD 카드 맵 데이터와 순정 `BIN/APPNAVI`는 그대로 유지하세요)*

---

## 저장소 구조

```text
genesis-dh-g80-gcs-aa/
├── src/hud_bridge/        # 오픈소스 C HUD/클러스터 브릿지 + 단위/실제 D-Bus 테스트 + ABI 게이트
├── installer/             # 차량용 영구 설치기 및 3중 안전 부팅 스크립트 (POSIX dash)
├── patches/               # 선언형 바이너리 패치 오프셋(JSON), ALSA 패치 규칙, tar 매니페스트
├── tools/                 # Windows 네이티브 1-Click GUI(.exe)/CLI 빌더 & WSL/Linux 빌더
├── .github/workflows/     # GitHub Actions CI (i386 브릿지 자동 빌드·테스트 + Windows .exe 배포)
├── docs/                  # 아키텍처, 안전/복구 가이드, 알려진 이슈, 변경 이력
├── LICENSE                # MIT License + 자동차/OEM 펌웨어 면책 고지
└── README.md
```

---

## PC에서 SD 카드 패키지 빌드하기

### 방법 1 (추천): Windows 1-Click GUI (`.exe` — WSL·설치 불필요)

1. 현대자동차 내비게이션 업데이터로 `GENESIS_G80_2018_DIS_GCS` 폴더를 다운로드합니다.
2. 해당 개발 브랜치의 Windows EXE를 빌드한 뒤 실행합니다. 기존 upstream 릴리스 EXE에는 이 개발판 UX가 포함되어 있지 않습니다.
3. **SD 선택:** 연결된 이동식 FAT32 드라이브 목록을 자동 검색합니다. 상태 배지, 활성 복구 마커 및 순정 AppUpgrade 백업 여부를 확인합니다. 직접 선택 및 새로 고침도 가능합니다. 순정 DH XML이 없는 경우 차량에서 업데이트가 인식되지 않을 수 있다는 경고를 표시합니다.
4. **작업 선택:** 패치 설치/업데이트는 공식 G80 펌웨어 폴더, PC 검증본 저장 위치, DPI(기본값 190 권장)를 설정합니다. 기존 검증 패키지 사용도 선택할 수 있습니다. 복구는 임시 순정 부팅(DISABLE_GCS) 또는 완전 복원(UNINSTALL_GCS) 요청 중 선택하며 펌웨어 파일이 필요하지 않습니다.
5. **확인 및 실행:** SD 드라이브, 변경 대상, 백업 예정 상태를 확인합니다. 고급 옵션은 접혀 있으며 KEEP_INSTALLER, RESET_GCS_WATCHDOG, GCS_DIAG를 명시적으로 선택할 수 있습니다. 모든 SD 변경은 기본값 아니오인 최종 확인을 거친 뒤 작업합니다. 진행률과 상세 로그를 표시하며 작업 중에는 다른 작업을 막습니다.
6. SD 없이 PC 검증 패키지만 생성하려면 첫 화면의 보조 버튼을 사용합니다. 검증된 PC 패키지와 이전 SD 백업은 보존합니다.

**SD에 바로 쓰기:** 새 버전은 PC 검증본을 먼저 생성하고 확인된 이동식 MBR/FAT32 SD(오프셋 0 초과, 타입 0B/0C)에 검증된 설치 파일만 복사합니다. 이미 생성한 PC 패키지도 재검증 후 복사할 수 있습니다. SD 자동 포맷은 하지 않으며, 카드 교체·검증되지 않은 충돌·공간 부족 시 중단합니다. 기존 순정 AppUpgrade 및 확인된 이전 설치 파일은 백업합니다.

**지도 SD에 복사할 때:** 기존 순정 AppUpgrade가 있으면 먼저 AppUpgrade.stock.bak으로 복사해 보존하고 기존 백업을 덮어쓰지 마세요. MAP/DATA 없는 전용 업데이트 SD 또는 KEEP_INSTALLER 마커가 있는 SD는 설치 트리거를 재사용합니다.

**개발판 주의:** 이 경로는 PC 패키지 준비 전용입니다. 실차 설치·복구 승인이 아니며 순정 SD와 공식 다운로드를 별도로 보존하세요. 빌드 중에는 입력 변경을 막고, 창 닫기는 확인합니다(기본값은 계속 기다리기). 검증 후 이동이 실패하면 보존 경로를 안내합니다. 기존 SD 점검과 로그 수집 기능은 유지됩니다.

포크 자체 버전은 CalVer YY.M.N (현재 개발판 27.1.4), upstream 기준은 emrdole-kr v1.2.3으로 별도 표기합니다. 온라인 업데이트 개발판은 [릴리스 확인 및 수동 업데이트 안내](docs/BUILDER_ONLINE_UPDATE.md)를 확인하세요.

**SD 마커 관리:** 위저드 첫 화면에서 차량용 SD 최상위를 선택하면 마커 상태를 표시하고, 마지막 확인 단계에서 변경할 마커를 요약합니다. Windows의 이동식 FAT32 루트 중 확인된 DH 지도/설치 패키지 카드만 변경할 수 있습니다. DISABLE_GCS·UNINSTALL_GCS·KEEP_INSTALLER는 생성/해제, RESET_GCS_WATCHDOG·GCS_DIAG는 생성합니다. 완전 복원 요청은 기본값 아니오인 확인창을 요구하며 실제 차량 복원은 PC에서 실행하지 않습니다. SD가 바뀌거나 파일이 불명확하면 변경을 거부합니다. **루트 변경 버튼은 실제 차량용 SD만 대상으로 사용하세요.** 이 위저드의 Windows 실제 Tk 화면과 물리 SD 작업은 아직 검증하지 않았습니다. 헤드리스 상태·실행 계획 시험과 실제 차량 확인은 별개입니다.

*(Python 소스에서 직접 실행하려면 cryptography를 설치하고 브리지를 Linux/WSL의 src/hud_bridge/build_and_test.sh로 소스 빌드해 prebuilt/에 두거나 --bridge-dir로 지정한 뒤 실행하세요. 새 릴리스에는 별도 .so를 게시하지 않으며, Windows EXE에는 모두 포함됩니다.)*

### 방법 2: Linux / WSL2 CLI (소스에서 브릿지까지 직접 컴파일)

```bash
sudo apt update
sudo apt install -y partclone e2fsprogs gcc-multilib libc6-i386 dash file binutils python3
# (선택) 실제 32비트 libdbus-1 단위 테스트:
sudo apt install -y libdbus-1-3:i386

./tools/build_sd_package.sh /path/to/GENESIS_G80_2018_DIS_GCS ./sd_output --aa-dpi 190
```

빌더는 다음 과정을 자동으로 수행합니다:
1. 사용자의 `GENESIS_G80_2018_DIS_GCS`에서 `:decrypt/genesis.keystore`를 로컬 추출
2. `HU/images/NP/rootfs.img`를 복호화해 필요한 파일만 직접 추출(네이티브 빌더는 3.2 GB 임시 파일 0개)
3. 선언형 패치(`patches/binary_patches.json`, `patches/asound_patch.json`) 적용 및 **15/15 비트-정확 MD5 검증**
4. 오픈소스 `libaa_hud_bridge.so`, `libnavi_tbt_guard.so` 스테이징/빌드(엄격한 32비트 ABI 게이트 + 단위/실제 D-Bus 테스트)
5. 결정론적(deterministic) tar 패키지 생성, `install_gcs_v1.sh`의 빌드 종속 MD5 9개 자동 갱신, `AA_DPI.txt` 생성, **23/23 전체 MD5 검증**

---

## Android Auto DPI 조절 방법

| DPI 값 | 특징 |
| :--- | :--- |
| `240` | **순정 기본값** (큰 아이콘/글씨 — `AA_DPI.txt`에 `240` 지정) |
| `200` | 약간 넓게 |
| **`190` (패치 기본값)** | `liblinux-head-unit_v21.so` 패치 기본값 (`0xe72e: 0xf0 -> 0xbe`, 별도 파일 불필요) |
| `180` | 쾌적 |
| `160` | Coolwalk 넓은 분할화면 |
| `120~140` | 초광역 (작은 글씨, 정보량 최대) |

- **빌드 시**: GUI 드롭다운 또는 CLI `--aa-dpi <값>` 지정 (패치 기본값 `190` 외 값 선택 시 `AA_DPI.txt` 자동 생성)
- **설치 후 변경 (재설치 불필요)**: SD 카드 최상위에 `AA_DPI.txt` 파일을 만들고 원하는 숫자(`100`~`260`) 한 줄만 저장한 뒤 안드로이드 오토를 다시 연결하면 즉시 적용됩니다. (`AA_DPI.txt`를 지우거나 `default`를 적으면 패치 기본값 `190`으로 복귀, 순정 값으로 돌리려면 `240` 입력)

---

## 차량 설치 및 업그레이드 방법

> **⚠️ 주의 (SD 카드 오류 방지)**  
> 현대자동차 내비게이션 업데이터에서 **`GENESIS_G80_2018_DIS_GCS`를 차량용 DH SD 카드에 직접 다운로드하지 마세요!**  
> 반드시 **PC의 별도 폴더**에 다운로드한 뒤, 차량 SD 카드의 순정 `BIN`, `LIB`, `DATA`, `.lge.upgrade.xml`(`DH.KOR...`)을 유지한 채 `sd_output/` 파일만 최상위에 복사해야 합니다. (`GenesisDH_Builder.exe`의 **`[SD 카드 점검]`** 버튼으로 사전 확인 가능)

### 1. 순정 DH 차량 최초 설치
1. `sd_output/` 안의 **모든 파일**을 기존 DH SD 카드 최상위(루트)에 복사합니다.  
   *(기존 지도 데이터와 순정 `BIN/APPNAVI`, `LIB`는 절대 삭제하지 마세요. 모든 DH 맵 버전을 자동 지원합니다.)*
2. 차량에 SD 카드를 삽입하고 `[설정 → 일반 → SW 정보/업데이트 → 업데이트]`를 누릅니다.
3. 설치기는 검증된 후보를 스테이징합니다. 개발판에서는 강제 재부팅하지 않습니다. 결과를 확인하고 정차 상태에서 재시작해야 시험 부팅이 가능합니다.

### 2. 기존 `v1.0` ~ `v1.2.2` 설치 차량 업그레이드
복구 개발판은 모든 업데이트를 순정 상태에서 스테이징합니다. 기존 설치가 있으면 `DISABLE_GCS`로 순정 부팅한 상태에서만 진행합니다.
1. SD 카드 최상위에 `sd_output/`의 모든 파일과 함께 빈 파일 **`DISABLE_GCS`** 를 만듭니다.
2. 1회 리셋/재부팅하면 순정 DH로 부팅됩니다.
3. `[설정 → 일반 → SW 정보/업데이트 → 업데이트]`를 누릅니다.
4. 설치기는 `DISABLE_GCS`를 자동 해제하지 않습니다. 검증된 스테이징 결과를 확인한 후 정차 상태에서 마커를 제거하고 별도로 재시작합니다.

---

## 비상 복구 & 1-Click 완전 삭제

SD 카드 최상위에 빈 파일을 넣고 재부팅(또는 리셋)하면 화면 먹통 상태에서도 즉시 동작합니다.

| 파일명 | 동작 |
| :--- | :--- |
| `DISABLE_GCS` | 오버레이를 건너뛰고 **순정 DH**로 임시 부팅 (오버레이 유지) |
| `UNINSTALL_GCS` | `/etc/rc.d/rc.sysinit` 원본 복원·검증 후 순정 부팅 (개발판은 복구 파일 보존) |
| `RESET_GCS_WATCHDOG` | 자동 복구 카운터(`.boot_fail_count`)를 0으로 초기화한 뒤 마커를 `.done`으로 개명(1회성) |
| `GCS_DIAG` | 콜드부팅 진단 스냅샷을 `proj_logs/v1_cold_boot_diag.txt`에 저장 |

자세한 내용은 [docs/SAFETY_AND_RECOVERY.md](docs/SAFETY_AND_RECOVERY.md)를 참고하세요.

---

## 버그 제보 방법

1. `GenesisDH_Builder.exe`에서 **`[SD에 GCS_DIAG 만들기]`** 를 누릅니다 (또는 SD 카드 최상위에 빈 파일 `GCS_DIAG` 생성).
2. 차량에서 평소처럼 주행하며 증상을 재현합니다. *(요청된 부팅 스냅샷만 저장; 주행 중 30초 주기 SD 쓰기 제거)*
3. SD 카드를 PC에 꽂고 **`[버그 로그 묶기 (.zip)]`** 를 눌러 `bug_report_*.zip`을 생성합니다. *(전화번호 자동 마스킹)*
4. **`[GitHub 버그 제보 열기]`** → `🐛 버그 제보` 선택 → 양식 작성 및 `.zip` 파일 드래그 앤 드롭.

---

## 문서

- [아키텍처 (docs/ARCHITECTURE.md)](docs/ARCHITECTURE.md)
- [안전장치 및 복구 가이드 (docs/SAFETY_AND_RECOVERY.md)](docs/SAFETY_AND_RECOVERY.md)
- [알려진 이슈 및 로드맵 (docs/KNOWN_ISSUES.md)](docs/KNOWN_ISSUES.md)
- [변경 이력 (docs/CHANGELOG.md)](docs/CHANGELOG.md)

---

## English Summary

`genesis-dh-g80-gcs-aa` provides an open-source, DMCA-safe persistent overlay installer, native 32-bit i386 `LD_PRELOAD` HUD/cluster TBT & iPod media bridges, declarative binary patch manifests, and a 1-click PC SD-card package builder to run **2018 G80 GCS (`DHPE.KOR.SOP.03.057`) + Android Auto** on **2014–2015 Genesis DH (DIS 2.0)**.

No proprietary Hyundai/Genesis/LG firmware, binaries, PDFs, or keys are distributed. Supply your own official `GENESIS_G80_2018_DIS_GCS` download from Hyundai Navigation Updater and run `tools/build_sd_package.sh` (or `tools\build_sd_package.bat` on Windows/WSL2). All modifications live inside `/usr_data/dh_gcs_v1` with a single reversible hook line in `/etc/rc.d/rc.sysinit` and layered recovery (not a guarantee against bricking) (`UNINSTALL_GCS`, `DISABLE_GCS`, 3-strike watchdog).

## License

MIT License — see [LICENSE](LICENSE).
