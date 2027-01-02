# 설치 마법사 UI 재설계 노트 (CustomTkinter 3화면)

기존 ttk `vista` 마법사(스크롤 없음, 좁은 화면·125%/150% DPI에서 잘림)를
`CustomTkinter 6.0.0` 기반 3화면 유틸리티로 처음부터 다시 설계한 기록이다.
백엔드·안전 엔진(`tools/builder_workflow.py`, `tools/builder_updater.py`)과
`tools/gui_builder.py`의 기존 위저드/헬퍼 함수는 그대로 두고, 새 창은
`tools/modern_ui.py`의 `ModernWizardApp`이 담당한다. `tools/gui_builder.py`의
`main()`만 `_create_app()`을 통해 새 창을 띄운다.

## 참고한 실제 사례와 빌려온 패턴

| 참고 사례 | 확인한 내용 | 이 앱에 적용한 패턴 |
| --- | --- | --- |
| Raspberry Pi Imager 2.0 (2025-11 재설계) | 단계별로 창 전체를 쓰는 위저드, 넉넉한 여백, 현재 단계에 필요한 설명·검증 피드백만 표시 | 한 화면에 한 가지 결정만 두는 3화면 흐름, 제목·설명 1줄, 본문 카드 분리 |
| balenaEtcher 메인 흐름 | `Source → Target → Flash` 선형 3단계, 대상 드라이브 목록에서 용량·안전성 확인, 큰 단일 진행률, 완료 화면 분리 | SD 카드 카드 목록(용량·종류·패치 상태 pill), 실행 화면의 큰 진행률 → 완료 카드 전환 |
| Rufus 4.x 메인 다이얼로그 | 장치 속성 → 작업 → 옵션 순서, 진행률·상태 표시, 고급 옵션은 접어 둠 | 대상 SD 요약 칩, `▸ 고급 옵션` 접기 패널, 요약 카드로 실행 전 확인 |
| Microsoft Fluent 2 (Shapes / Layout / Typography / Button) | 4px 간격 램프(4·8·12·16·24), 카드 radius 12 / 버튼 radius 8, 한 화면에 Primary 버튼 하나, 위험 동작은 별도 색 토큰, 명확한 타입 계층 | 24px 바깥 여백·16px 카드 패딩·12px 섹션 간격, radius 12 카드/8 버튼, 하단 단일 CTA(완전 제거만 `#DC2626`), 18/13/12/11pt 계층 |
| CustomTkinter 6.0 문서 (Scaling / ScrollableFrame / Packaging) | Windows 자동 DPI 스케일링, `CTkScrollableFrame`은 자식 위에서도 휠 스크롤, PyInstaller 최신 버전은 hook으로 theme/font를 포함하며 필요 시 `--collect-data/--collect-all` 명시 | 본문 전체를 `CTkScrollableFrame`으로 감싸 `720x580`·고배율에서도 잘리지 않게 함, `--collect-all customtkinter`와 6.0.0 핀 고정 |

## 화면 구성

1. **SD 카드 선택 (Home)**
   - `↻ 새로 고침`, `직접 선택…`, `진단 로그 ZIP` 링크
   - 감지된 이동식 FAT32 SD를 카드로 표시: 드라이브 경로, 종류 pill(`순정 지도 SD` / `업데이트 전용 SD` / `설치 파일 SD`), 패치 상태 pill(`처음 쓰는 순정 SD` / `설치 파일 있음` / `임시 순정 모드 켜짐` / `완전 복원 요청`), 켜진 마커 pill, 여유 공간
   - 카드를 클릭하면 선택(테두리 강조)되고 아래 상태 카드에 `현재 상태 · 순정 백업 · 다음 할 일` 표시
   - `SD 카드 없이 PC에서만 만들기`, `SD 검사`, `문제 제보` 링크
2. **작업 선택 & 설정**
   - 대상 SD 요약 칩 + `SD 변경`
   - 큰 선택 카드 2개: `설치 · 업데이트` / `복구 · 제거` (선택 시 파란 테두리·연한 배경)
   - 설치: 펌웨어 폴더·PC 저장 폴더(경로 확인은 기존 작업자 스레드+디바운스 그대로), DPI 세그먼트(`190 권장` / `240 순정` / `직접 입력`), `기존 설치 파일 사용`, 접힌 `▸ 고급 옵션`(기존 순정 설정 해제, `DISABLE_GCS_ONCE`, `KEEP_INSTALLER`, `RESET_GCS_WATCHDOG`, `GCS_DIAG`)
   - 복구: 3개 라디오 카드(`1회성 순정 부팅` / `계속 순정 부팅` / `완전 제거`)와 인라인 `GCS_DIAG`·`RESET_GCS_WATCHDOG` 토글
   - 하단 요약 카드가 입력에 따라 실시간 갱신, 확인 대화상자는 `default=NO`
3. **실행 · 완료**
   - 중앙 진행 카드: 큰 둥근 진행률 바 + `45% · SD에 복사·검증 중` 한 줄
   - 완료 시 같은 자리에서 완료 카드로 전환: 체크 아이콘, `완료`, `차에서 할 일` 3줄, 접힌 `▸ 자세히 보기`(폴더 열기 버튼 + 로그 뷰어)
   - 실패 시 `작업 중단` 카드로 전환되고 `자세히 보기`가 자동으로 열림

## 공통 셸

- 상단 60px 바: 앱 이름 + `v27.1.9` pill + (새 버전이 있을 때만) `릴리스 열기` 링크 + `업데이트 확인`
- 고정 하단 바: 왼쪽 `← 뒤로`(2화면에서만 활성), 오른쪽 단일 CTA. `완전 제거`만 빨강(`#DC2626`)으로 바뀜
- 라이트/다크 색 튜플과 `set_appearance_mode("System")`, 글꼴 `Malgun Gothic`(비Windows/헤드리스에서는 대체 글꼴)
- 본문은 항상 `CTkScrollableFrame` 안에 있어 최소 크기 `720x580`과 Windows 125%/150% 배율에서도 컨트롤이 잘리지 않음

## 안전 불변식 유지

- `tools/builder_workflow.py`, `tools/builder_updater.py`: **변경 없음** (허용 목록·드라이브 유형·볼륨 시리얼 재확인·`AppUpgrade.stock.bak` 보존·마커 쓰기 모두 기존 함수 호출)
- `tools/gui_builder.py`: 기존 위저드/헬퍼 함수는 그대로 두고 `main()` 진입점만 `modern_ui.ModernWizardApp`으로 위임. 인자(`--apply-update` 등)가 있으면 기존처럼 GUI 전에 `2`로 종료
- 확인 대화상자는 모두 `messagebox.askyesno(..., default=messagebox.NO)`
- SD 스캔·점검·로그 ZIP·실행은 백그라운드 작업자 + 세대(generation) 번호로 오래된 결과를 무시하고, 작업 중에는 모든 조작을 잠금
- `1회성 순정 부팅`을 복구 화면 선택지로 추가하면서, `DISABLE_GCS`/`UNINSTALL_GCS` 복구는 기존 `wizard_marker_operations`에 그대로 위임하고 `DISABLE_GCS_ONCE`만 같은 규칙의 새 순수 함수(`recovery_marker_operations`)로 처리

## 워크플로 변경 (권한 때문에 별도 업로드 필요)

현재 자동 푸시 토큰에는 `.github/workflows/*` 쓰기(`workflows`) 권한이 없어
워크플로 변경은 이 브랜치의 커밋에 포함되지 않았다. 아래 두 파일을 GitHub 웹에서
`feat/customtkinter-ui` 브랜치의 같은 경로로 덮어써야 릴리스 빌드에 반영된다.

- `.github/workflows/ci.yml`: `Install Python test dependencies`에 `customtkinter==6.0.0` 추가
- `.github/workflows/release.yml`: `pip install`에 `customtkinter==6.0.0`, `py_compile` 목록에 `tools/modern_ui.py`, PyInstaller에 `--collect-all customtkinter`와 `--hidden-import modern_ui` 추가

## 로컬 검증과 미검증 항목

- 헤드리스 단위 테스트: `tests/test_modern_ui.py`(가짜 `tkinter`/`customtkinter`로 화면 전환·확인 기본값·마커 연산·실행/완료·업데이트 링크·패키징 설정 검증) + 기존 테스트 전부 유지
- CustomTkinter 6.0.0 휠의 실제 위젯 `__init__` 시그니처로 모든 생성자 인자를 정적 검증
- **Windows 실기 미검증**: PyInstaller `.exe` 실제 실행, Light/Dark 시스템 전환, 125%/150% DPI 배율, 실제 SD 카드/차량 동작
