# Debian Codex CLI 인계 — KR DH QEMU 검증

## 목표 / 변경 전 확인

대상: `nu4ddi4/genesis-dh-g80-gcs-aa`, `fix/recovery-guard-v1`.
[RECOVERY_GOAL.md](RECOVERY_GOAL.md)의 P0/P1을 먼저 읽는다. 이 개발 브랜치는
v1.2.3 감사 PR #4 기준이다. **GitHub main/원본 upstream 수정 또는 머지/태그/릴리스,
실차 연결·설치·전원 조작 금지.** 모든 시험은 임시 호스트 파일이나 QEMU 복사본에서만 한다.
현재 복구 분기의 실제 차량 검증/전체 SD 패키지 빌드는 없으며, 파일시스템 모의 테스트만 수행했다.

## 준비물 (사용자 로컬에서 보유/정상 취득한 파일만)

- Debian Linux, QEMU x86, Python, GCC, e2fsprogs 등.
- OpenDH DevKit: `https://github.com/Open-DH/DevKit` — 검토한 기준 커밋
  `460e39e623feccfad6a96da06f5b1702da874d6d`
- OpenDH firmware-unpacker: `https://github.com/Open-DH/firmware-unpacker`
  — 기준 `e937c4f372046cd2d799905ed0a4f9348ac2c725`
- **한국형 DH 9.2 공식 DH.KOR.SOP.10.065** 업데이트: 공식 업데이터에서 받은
  완전한 패키지. DevKit 제공 프로필에는 `boot.raw`, `rootfs.raw`, `vmlinuz`가 필요하다.
  다른 버전이면 SHA256을 비교하고 적합한 프로필을 만든다. 차종/펌웨어를 기억으로 가정하지 않는다.
- **별도 2018 G80 DHPE.KOR.SOP.03.057** 공식 패키지: B의 기존 SD 빌더
  입력으로 쓰는 것. DH 이미지와 바꾸어 쓰지 않는다.
- 공식 OEM 원본, 복호화 키, 이미지, 바이너리, 생성된 SD 패키지는 GitHub·공개 로그에
  넣지 않는다. 사용자가 이미 보유한 파일과 로컬 경로만 요청/사용한다.

공식 가이드: [DevKit Getting Started](https://github.com/Open-DH/DevKit/blob/460e39e623feccfad6a96da06f5b1702da874d6d/docs/getting-started.md),
[KR profile results](https://github.com/Open-DH/DevKit/blob/460e39e623feccfad6a96da06f5b1702da874d6d/docs/regions.md),
[emulator commands](https://github.com/Open-DH/DevKit/blob/460e39e623feccfad6a96da06f5b1702da874d6d/docs/emulator.md),
[external test suites](https://github.com/Open-DH/DevKit/blob/460e39e623feccfad6a96da06f5b1702da874d6d/docs/suites.md).
DevKit은 실차가 아니라 QEMU 복제본에 한해서만 쓰인다.

## 실행 순서

1. 대상 브랜치를 별도 checkout; `git status`와 HEAD 기록. 호스트 테스트 3개를 먼저
   통과시킨다. 기존 워크플로 수정은 금지한다.
2. 위 DevKit과 unpacker를 **별도** 디렉터리에 clone한다. DevKit 설정 가이드에 따라
   필요한 의존성을 설치하고 `./genesisctl doctor`로 확인한다. 원본 업데이트 파일은
   읽기만 하고 이미지 작업은 별도 디렉터리에서 한다.
3. 사용자의 공식 KR 패키지로 unpacker를 실행한다. 생성 경로 예:
   `~/genesis-images/kr-sop-10.065`. 원본 임의 수정 금지.
4. DevKit에서 아래 예시대로 정확한 프로필을 명시한다. `profile check --help`와
   각 명령의 도움말을 확인해 실제 선택된 프로필 및 SHA를 기록한다.

```sh
export OPENDH_QEMU_ASSETS="$HOME/genesis-images"
./genesisctl profile check kr-sop-10.065
./genesisctl emulator --profile kr-sop-10.065 prepare
./genesisctl emulator --profile kr-sop-10.065 start --wait 300
./genesisctl emulator --profile kr-sop-10.065 test --suite smoke
./genesisctl emulator --profile kr-sop-10.065 test --suite input
./genesisctl emulator --profile kr-sop-10.065 snapshot save stock-baseline
```

5. 먼저 게스트에서 원본 `rc.sysinit` 시작 시점, /usr_data와 /navi 마운트 여부,
   파일시스템 및 여유 공간, /app이 순정에서 별도 마운트인지, dash/cmp/md5sum/sync
   사용 가능 여부를 **읽기 전용**으로 확인한다. 프로필의 /usr_data 크기는 실차가 아닌
   에뮬레이터용 768 MiB일 수 있으며, B는 1.2GB 이상을 요구한다. 작은 공간 거부
   테스트와 실제 차량에서 확인된 크기의 프로필 테스트를 분리하고, 단순히 기준
   완화로 통과시키지 않는다.
6. 사용자 보유 G80 공식 파일로 B 빌더가 23개 페이로드를 생성하는지 검증한다.
   DevKit suite의 `ctx.push`와 `ctx.run` 인터페이스로 **격리된 게스트 내부**에만
   복구 코드/검증된 페이로드를 전달한다. 임시 테스트 root부터 시작하여 스냅샷을
   복원할 수 있는 상태에서만 전체 설치 경로를 테스트한다. 실제 차/물리 장치에
   접속하거나 파일을 쓰지 않는다.
7. 다음 시나리오를 테스트하고 상태·종료코드·로그·스크린샷(공개 금지)을 로컬에 기록한다.

| 케이스 | 합격 조건 |
|---|---|
| 순정 시작 및 새 후보 스테이징 | root 훅과 백업 일치, 후보 준비 전 활성화 0건 |
| SD I/O 실패 및 부족한 공간 | 기존 활성본과 순정 파일 보존; 실패 후보 미활성화 |
| 저널 전후, 첫 rename 후, 두 번째 rename 후 QEMU 중단 | 다음 부팅에서 이전본 또는 순정, 무한 오류 루프 없음 |
| 첫 설치 미확인/정상 boot 확인 | 미확인→순정, 확인→후보 고정, 지난 정상본 보존 |
| 새 버전 corrupt 또는 필수 mount 실패 | 부분 mount 역순 해제; 다음 시작 검증된 이전본/순정 |
| DISABLE/UNINSTALL | 후보 교체보다 우선; 공장 startup 복원 해시 일치; 복원 실패 시 백업 보존 |
| RESET 재삽입/남은 마커 | 일회성; 워치독 반복 초기화 없음 |
| HOME/AA 미연결 상태, 짧은 재시작/웜부팅 | 애플리케이션 프로세스 체크 오탐 기록 및 안전한 폴백 |
| QEMU baseline 재현 및 반복 | 정상 시작 10회. 새 코드 적용 전/후 차이 및 모든 실패 기록 |

전원 장애 주입은 **QEMU 게스트/디스크 복제본에서만** 수행한다. DevKit snapshot·reset의
실제 동작을 문서로 확인한다. 물리 플래시의 정전 내구성은 이 테스트로 판정할 수 없다.
모델링하지 않는 MICOM/실물 카메라·핸들·앰프·SCC 등은 “미검증”으로 기록한다.

8. 결함 발견 시 현재 브랜치에서 재현 테스트를 만들고 최소 수정 후 전체 테스트 재실행.
   저장소에는 소스, 테스트와 숫자 기반 결과 문서만 push. 에뮬에서 검증된 사항과
   미검증 사항을 나눠 기록하고, 물리 실차 시험은 사용자 별도 승인 전 진행하지 않는다.

## CLI에 전달할 프롬프트

> nu4ddi4/genesis-dh-g80-gcs-aa의 fix/recovery-guard-v1 브랜치를 가져와
> docs/RECOVERY_GOAL.md와 docs/EMULATOR_HANDOFF.md를 기준으로 B 안정화의
> 한국형 DH QEMU 검증을 이어서 진행해줘. 공식 DH/G80 파일이 로컬에 있으면 사용하고,
> 없다면 필요한 경로만 알려줘. 먼저 호스트 테스트를 재실행하고, OpenDH DevKit에서
> KR 10.065 프로필을 검증해. 준비 완료 후 가상 머신에만 장애를 주입해서 수용 기준을
> 검사하고 결함을 수정해. 실제 차량에는 접속하지 말고, main/upstream/워크플로 수정
> 및 머지/릴리스는 하지 마. 모든 변경과 결과는 대상 브랜치에 기록하고 OEM 파일은
> 커밋하지 마. 실차와 에뮬레이터 결과를 반드시 구별해 보고해.
