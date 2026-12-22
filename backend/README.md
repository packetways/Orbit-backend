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
- 원본은 처리 후 삭제한다. 작업 파일은 완료 또는 실패 1시간 후 접근을 차단하고 서버 시작 시 및 30초마다 정리한다. 작업 폴더와 커뮤니티 DB의 합산 한도는 10 GB(10,000,000,000 바이트)이며 처리 중인 건당 192 MiB를 예약한다. 공간 부족 시 HTTP 507을 반환한다. 모델, 추천 예제, 임시 요청 버퍼, 로그는 별도다. 업로드 응답의 HttpOnly 쿠키를 보관해야 상태 조회와 결과 다운로드가 가능하다. API와 미디어는 no-store다. 기존 mock/check.py는 쿠키를 유지하지 않아 별도 쿠키 세션이 필요하다.

## 커뮤니티

최신 Orbit/frontend/app/community-api.md 계약에 맞춰 health에 community=ready를 반환한다.
글과 댓글은 공개되며 수정 및 삭제용 비밀번호는 Django 해시로만 저장한다.
중복 투표는 브라우저 쿠키 기준으로 차단한다. 쿠키를 지우면 다시 투표할 수 있다.
게시자가 직접 첨부한 본인 작업의 PLY, 카메라, 썸네일, 처리된 입력 이미지는 공개된다.
이 사본은 .cache/django/community.sqlite3에 글과 함께 보관하며 글을 삭제하면 같이 삭제한다.
비공개 작업은 원래 만료 시각을 유지한다. SQLite 임시 저널은 합산 한도에서 제외한다.

테스트는 의존성이 설치된 Python에서 python backend/test_community.py로 실행한다.

## 첫 업로드와 카탈로그

브라우저는 /app/ 또는 /app/index.html 응답에서 orbit_owner 쿠키를 받는다. API를 직접 병렬 호출할 때도 먼저 /app/을 한 번 요청하고 같은 쿠키를 공유한다. 첫 POST만으로 시작하는 단일 업로드도 지원한다.
python backend/test_parallel.py는 별도 임시 저장소에서 GPU 없이 첫 10건의 소유권을 검증한다.

카탈로그는 서버 시작 시 .cache/django/catalog 아래의 기존 model_embedding.json을 읽어 메모리에 보관한다. 추가 및 교체 후에는 작업이 없을 때 서버를 재시작한다.
