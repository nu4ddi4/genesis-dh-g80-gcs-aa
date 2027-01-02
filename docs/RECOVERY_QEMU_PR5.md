# PR #5 한국형 QEMU 회귀 기록 · 2027-01-02

제품 기준 b32a68e, 작업 브랜치 local/recovery-guard-pr5, DevKit 460e39e.
[이전 호스트 기록](RECOVERY_HOST_PR5.md)의 게스트 미실행 항목을 갱신한다.
아래 결과는 모두 QEMU 모의 환경에서 얻었다. 실차 설치 판단에 사용할 수 없다.

## 환경과 재현 명령

```sh
cd ~/projects/DevKit
export OPENDH_QEMU_ASSETS="$HOME/genesis-images"
./genesisctl profile check kr-sop-10.065
# 순정 반복용 상태만 사용. 기존 기본 게스트와 별도다.
stock() { ./genesisctl emulator --profile kr-sop-10.065 --state-dir "$HOME/genesis-qemu-pr5-stock-repeat" "$@"; }
# 확장 시험 전용
ext() { ./genesisctl emulator --profile "$HOME/genesis-images/kr-sop-10.065-extended-test.json" --state-dir "$HOME/genesis-qemu-extended-test" "$@"; }
stock status
ext snapshot list
```

- QEMU 10.0.13/KVM, 1 vCPU, RAM 2048 MiB, MICOM UART 모의, 오디오 출력 없음.
  KR 10.065의 boot.raw, rootfs.raw, vmlinuz 해시 3/3 일치. DevKit 호환 패치 적용.
- 순정은 별도 상태에서 `stock prepare` 후 `stock start --headless --wait 180`,
  `stock shell -c 'pidof AppHomeMenu UIStateManagerDaemon dhavn_wm'`, `stock stop` 반복.
  stop은 게스트 sync 후 QEMU quit이다. 차량 전원 시퀀스와 다르다.
- 확장은 /usr_data만 768 → 4096 MiB로 변경. 설치 소스는 게스트 내부 qemu-sd 폴더.
  지도 대용은 64 MiB FAT32 파일과 시험 전용 rc.sysinit 루프 마운트 한 줄이다.
  fstab은 /navi vfat ro를 지정한다. 실제 SD와 차량 파티션 용량은 알 수 없다.

## 인계 자료 대조

기본 smoke 11/11, input 8/8(hello, evdev), 공간 부족 4/4. 확장 smoke 11/11,
스테이징 6/6. 초기 input 0건은 제외했다. 초기 스테이징 1건 실패는 Context.push가
timeout 인자를 받지 못한 시험 코드 오류였다. 이후 성공 보고서와 구분했다.
G80 23/23 및 32비트 mock 성공은 인계 결과이며 실제 D-Bus는 생략됐다.

## 이번 실행

- 순정 10/10. 매회 DevKit ready, 홈·UI·WM 프로세스, GCS 및 시험 훅 부재 확인.
- 확장 활성화 10/10. 첫 부팅은 인계 스냅샷 재확인, 2차는 실행 중 상태 확인,
  3~10차는 새로 8회 시작했다. ready/healthy 일치, pending·hold 없음, 카운터 0,
  부팅 성공 파일, /app 및 /navi, 홈·UI·WM·실제 AppProjection 실행 경로 확인.
- DISABLE로 순정 부팅. boot_hook_v1.sh 누락 시 설치 거부, 활성본 manifest 보존.
  파일 복원 후 동일 빌드를 다른 세대 ID로 재스테이징했고 23개 검증을 통과했다.
- `ext snapshot load pr5-followup-update` 후 게스트 /tmp에 둔 관리자 사본을 저널 직후,
  첫 rename 직후, 둘째 rename 직후에 각각 중단했다. 각 상태를 확인하고
  `ext stop --force`와 `ext start --headless --wait 180`으로 재기동했다.
  3/3 이전본 ID·manifest·헬스 확인. 실제 후보 실행 후 미확인 종료도 복귀했다.
  정상 확정 후 활성본 손상 시 이전본 복귀도 통과했다. force는 guest sync를
  생략한 QEMU quit이다. 물리 정전이나 쓰기 도중의 섹터 손상은 재현하지 않았다.
- 호스트 KVM 접근이 사라져 TCG로 전환됐다. KVM 스냅샷 복원 1회가 kvmclock
  오류로 실패했다. 디스크에서 재부팅 후 활성본·이전본을 확인하고 별도 TCG
  스냅샷 pr5-tcg-confirmed를 만들었다. 권한은 변경하지 않았다.
- TCG에서 필수 /etc/version.txt 바인드 소스를 격리하자 앞서 적용한 마운트가
  남지 않았고 순정 홈이 시작됐다. 다음 부팅에서 이전 정상본으로 복귀했다.
  실제 해제 순서는 호스트 모의 시험에서만 검사했다.

## UNINSTALL 결함과 수정

잘못된 백업 해시는 거부했다. 올바른 백업으로 UNINSTALL과 DISABLE을 함께 둔
시험에서는 순정 rc.sysinit이 일치했지만 /가 rw로 남았다. 재시도만 추가한
첫 수정도 실패했다. 실행 중인 기존 파일을 rc.sysinit.dh_pre_uninstall로 하드 링크해
마지막 링크를 보존하고, /proc/mounts에서 실제 루트 ro를 최대 4회 확인하도록 했다.
충돌하는 보존본을 덮어쓰지 않는다. TCG에서 `ext deploy`로 수정 관리자만 임시 적용한 뒤
재시험 1회에서 순정 파일 일치, 루트 ro, last_result와 순정 홈을 확인했다.

호스트 재시험은 `python3 tests/test_builder_render.py` 2종,
`python3 -m unittest discover -s tests -p 'test_recovery*.py'` 47/47,
sh·dash 문법 및 tools Python 컴파일 통과. 수정 전 전체 10회와 수정 후 표적 시험을
구분한다. 전체 SD 패키지 재빌드와 구형 관리자 자동 교체는 수행하지 않았다.

## 마커 및 종료 상태

- 수정본 8e58caf에서 블록 장치 자체가 읽기 전용이면 RESET을 소비하지 않고
  카운터 3과 hold를 유지했다. 쓰기 가능한 루프 장치를 ro로 마운트한 별도 모의
  조건에서는 .done으로 변경하고 ro로 복귀했다. 카운터 0과 정상 기동을 확인한 뒤
  다시 3으로 놓고 재부팅하니 재초기화 없이 순정으로 남았다. 두 경우 모두 이전
  세대는 시험 중 별도 보관했다. 손상된 후보도 게스트에서 관리자를 직접 호출해
  승격 거부와 활성본 ID 보존을 확인했다.
- 최종 작업 디스크는 pr5-tcg-confirmed로 돌아가 /usr_data/rc.sysinit.qemu-before-map을
  복원했다. 합성 지도 훅 제거, 백업과 바이트 일치, 루트 ro, /navi 없는 순정 부팅과
  관리자 보류 상태 부재를 확인한 뒤 종료했다. 이전 스냅샷에는 시험 훅이 남아 있으므로
  그 상태를 복원하면 다시 나타난다. 작업 디스크의 관리자는 시험 전 버전이다.

## 증거와 한계

- 순정 로그는 ~/genesis-qemu-pr5-stock-repeat/boots.log, 확장 로그와 명령은
  ~/genesis-qemu-extended-test/pr5-followup/ 아래 clean, stage, stage2, cuts,
  faults, faults2, tcg, uninstall, uninstall2, reset, cleanup 로그와 시험 스크립트에 있다.
  최초 콘솔 완료 표시 누락과 초기 합성 SD 쓰기 거부는 시험 절차를 고쳐 재확인했다.
  원본 보고서는 기본·확장 상태 폴더의 tests/에 있다. 로그·화면·이미지는 Git에서 제외했다.
- 최초 설치 미확인과 실제 umount 실패는 호스트 모의 범위다. 실제 SD 분리,
  플래시 내구성, AA 연결·통화·카메라·오디오·차량 제어, 차량 규격은 미검증이다.
  실차 접속·설치 0회. 추가 소프트웨어 설치와 원격 변경 없음.

## 최종 패키지 재빌드 및 독립 QEMU 회귀 (2027-01-02 13:40 KST)

코드 기준 43d237c (복구 관리자 수정 8e58caf). 앞선 결과의 미실행 항목인
전체 SD 패키지 재빌드와 수정 후 반복 부팅을 별도의 새 QEMU 상태에서 실행했다.
기존 시험 스냅샷, 원본 DH/G80 이미지와 작업 디스크는 변경하지 않았다.

| 최종 시험 | 결과 |
|---|---|
| 빌더 렌더링 2종·호스트 복구 회귀 | 렌더링 통과, 47/47 |
| 전체 G80 SD 패키지 재빌드·ABI gate | 23/23 페이로드 검증 통과 |
| 새 순정 QEMU 기준 부팅 | 통과, 홈/UI/WM 및 루트 ro |
| 확장 프로필 새 설치 스테이징 | 6/6, manifest·ready 검증, 부팅 전 미활성화 |
| 최종 패키지 반복 부팅 | 10/10 (매회 정상 종료 후 재시작) |
| UNINSTALL 복원 | 순정 시작 파일 백업과 일치, 루트 ro, 홈/UI/WM 정상, 복구 기록 유지 |
| 합성 지도 훅 제거 후 순정 재부팅 | 통과, 원래 QEMU 시작 파일 일치, /navi 미마운트 |
| 최종 자동 시험 종료 | 0, QEMU 정상 종료 |

Linux 빌더를 실행할 때 /usr/sbin을 PATH에 포함했다. 브리지 런타임 D-Bus
시험은 여전히 생략(--skip-tests); ABI gate는 통과했다. KVM 미사용으로 TCG
소프트웨어 에뮬레이션을 사용했다. 10회 각각 정상 UI 프로세스, 실제
AppProjection 실행 경로, /app과 /navi 마운트, boot_ok, healthy/ready 일치,
pending/hold 부재, 실패 카운터 0, 활성 manifest 및 설치된 독립 관리자 해시를
확인했다. 최종본의 UNINSTALL 순정 ro 복원은 임시 관리자 교체가 아닌 새로
생성한 실제 패키지 경로로 다시 확인했다. 기존 중단/손상/RESET 시험 결과는
앞선 코드 및 수정 후 표적 시험이며 이번 10회에서 전체 장애 매트릭스를
다시 실행한 것으로 해석하지 않는다.

재현: 별도 빈 디렉터리에서 다음 실행 후 [EMULATOR_HANDOFF.md](EMULATOR_HANDOFF.md)
의 확장 프로필 절차와 tests/qemu_stage_suite.py를 사용한다.

~~~sh
export PATH=/usr/sbin:/sbin:$PATH
python3 tests/test_builder_render.py
python3 -m unittest discover -s tests -p 'test_recovery*.py'
python3 tools/build_sd_package.py --g80-dir "$G80_DIR" --output-dir "$TRIAL/sd" --work-dir "$TRIAL/work" --skip-tests
~~~

로컬 증거: ~/recovery-pr5-final-43d237c/ 아래 host.log, build.log,
prepare.log, stage-results/report.md, run-qemu.sh, qemu.log, qemu.exit 및
격리된 qemu 상태. OEM 자료·빌드 결과·게스트 로그는 Git에 추가하지 않는다.
4GiB /usr_data와 64MiB 합성 FAT32 지도 조건은 실제 차량을 대표하지 않는다.
물리 저장장치 정전, 실제 SD, AA/통화/오디오/카메라·차량 안전 기능은 여전히
미검증이다. 실차 설치/릴리스 승인은 보류한다.
