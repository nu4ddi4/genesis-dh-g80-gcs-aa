# PR #5 호스트 회귀 기록

기준 206cd15, Debian, 2027-01-02. 변경 전 빌더 2종, guard 20건, activation 6건 통과.
추가 시험에서 수정 전 실패 9건을 확인했다.

| 수정 후 검사 | 결과 | 범위 |
|---|---|---|
| test_builder_render.py | 2종 통과 | 합성 입력, 각 23개 검사 호출 및 스크립트 해시 |
| test_recovery_guard.py | 26/26 | 임시 디렉터리에서 저널과 rename 전후 상태 재구성, 확인·롤백·마커 |
| test_recovery_activation.py | 7/7 | 가짜 mount/umount와 시계, 역순 해제 중 실패 시 종료 코드 2 |
| test_recovery_install.py | 11/11 | 설치기 일부 구간, 합성 SD 23개, tar 오류, 공간 부족, 임시 startup 백업·훅·ready |
| sh 및 dash 구문 | 각 5/5 | installer/*.sh 및 AppUpgrade |
| Python 컴파일 | 통과 | tools/*.py |
| 브리지 빌드 및 ABI | 2/2 | 임시 출력, SKIP_TESTS=1. 32비트 실행 파일 링크 실패로 런타임 시험 생략 |
| KR QEMU 정상 부팅 | 0/10 실행 | QEMU 10.0.13 및 KVM 확인, 게스트 입력 3개 미준비 |
| 실차 | 0회 | 접속·설치 없음 |

재실행 명령은 RECOVERY_GOAL.md에 있다.
저장 공간 기준 1,200,000 KiB를 유지한다. 현재본의 확인 기록, manifest 해시와 카운터를
검사한 후 여유가 있으면 이전 백업 삭제를 후보 준비 직전까지 미룬다. 백업 공간까지
필요하면 기존 정책대로 SD 사전 검증 후 먼저 회수하므로 이후 복사 실패 시 현재본만 남을 수 있다.
기존 복구 관리자와 해시가 다르면 자동 교체하지 않는다. 새 관리자 시험에는 순정 복제본을 쓴다.

실제 SD 패키지 생성, 전체 설치, 게스트 마운트와 해제, 실제 전원 중단, UI와 프로세스
헬스체크는 미검증이다. 이 결과로 차량 설치 또는 배포를 승인할 수 없다.

## 한국형 프로필 사전 검사

OpenDH DevKit 460e39e의 호스트 시험은 QEMU 준비 후 146/146 통과했다.
QMP에서 KVM 활성화를 확인했다. 게스트는 부팅하지 않았다.

2,526바이트 XML에서 DH.KOR.SOP.10.065(2024-10-11, 국가 코드 0)를 읽었고
DevKit이 kr-sop-10.065를 선택했다. 공식 파일 목록 307개 중 현지에 있는 XML,
essentials, boot.img, NP/rootfs.img, vr.img 5개는 크기와 CRC-32가 일치했다.
302개가 누락돼 전체 패키지 검사는 실패했다. 프로필 검사는 boot.raw, rootfs.raw,
vmlinuz가 없어 종료 코드 1을 반환했다. 이 세 파일의 SHA-256 대조는 남아 있다.
