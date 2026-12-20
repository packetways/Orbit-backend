# ORBIT 로컬 사진 서버

Windows PowerShell에서 레포 루트를 열고 실행한다.

    .\backend\start.ps1

http://127.0.0.1:8797/app/ 에서 사용한다. GPU ready가 출력되면 업로드할 수 있다. 실행 창에서 Ctrl+C로 종료한다. 이미 실행 중인 서버를 중복 실행하지 않는다.

## 설치와 점검

이 PC의 기존 CUDA PyTorch 및 IDOL 의존성을 사용한다. ORBIT_PYTHON은 Python 실행 파일, ORBIT_ASSETS는 idol-deps, idol-weights, idol-fewstep-review/k10/student.safetensors를 포함한 폴더다. 기본 가중치 루트는 이 저장소의 assets 폴더다. 모델과 프론트는 옆의 Orbit 폴더 또는 ORBIT_ROOT에서 읽는다. 다른 PC에서는 두 환경 변수를 지정하고 레포의 Windows GPU 설치 안내를 먼저 따른다. INT8은 이 PC의 Triton Windows와 Anaconda CPython 3.13 헤더에 의존한다.

    git submodule update --init third_party/idol-sdk
    python -m pip install --target .cache/web -r backend/requirements.txt
    python backend/engine.py
    python backend/server.py

위 python은 GPU 환경 실행 파일을 사용한다. engine.py는 추천용 SDK 예제 6개를 생성한다. 서버를 실행한 뒤 별도 창에서 점검한다.

    python ../Orbit/frontend/mock/check.py --real --base http://127.0.0.1:8797

## 범위

- Django WSGI와 Waitress 단일 프로세스, GPU 스레드 1개, 대기 10개. 상태와 결과는 .cache/django 안에 저장한다. 재시작 시 미완료 작업은 실패 처리한다.
- 기본 distill2_k10_g131072, ?mode=quality는 int8_steps20_g131072. 모드 변경 시 가중치를 다시 올린다. torch.compile은 끈다.
- JPG, PNG, WEBP 60 MiB, 32 MP, 가로세로 비율 6 이내. 영상은 501. 카메라 추가 정합은 비활성화되어 예측값과 reliable=false를 반환한다.
- PLY가 주 결과다. GLB/STL은 불투명도 밀도장을 marching cubes로 변환한 근사 메시다. Draco 압축 및 인쇄 적합성 검증은 하지 않는다.
- 원본은 처리 후 삭제한다. 작업 파일은 완료 또는 실패 1시간 후 접근을 차단하고 서버 시작 시 및 30초마다 정리한다. 작업 폴더 한도는 10 GB(10,000,000,000 바이트)이며 처리 중인 건당 192 MiB를 예약한다. 공간 부족 시 HTTP 507을 반환한다. 모델, 추천 예제, 임시 요청 버퍼, 로그는 별도다. 업로드 응답의 HttpOnly 쿠키를 보관해야 상태 조회와 결과 다운로드가 가능하다. API와 미디어는 no-store다. 기존 mock/check.py는 쿠키를 유지하지 않아 별도 쿠키 세션이 필요하다.
