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
- JPG, PNG, WEBP 60 MiB, 32 MP, 가로세로 비율 6 이내. 영상은 기능이 꺼진 경우 501을 반환한다. 카메라 추가 정합은 비활성화되어 예측값과 reliable=false를 반환한다.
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

## 비상업 연구·교육용 동영상 데모

이 기능은 [LoopMap 라이선스](https://huggingface.co/facebook/loopmap/blob/main/LICENSE)가 적용되는 비상업 연구용이다. 결과물에도 같은 용도 제한이 있다. API의 notice_url에서 작업별 안내와 라이선스를 확인한다.

- 검증 환경은 Windows, RTX 5070 Ti (SM 120), PyTorch 2.8.0+cu129, PyAV 17.1.0, Node 24다. video_cuda.py는 Windows의 NVIDIA 드라이버와 PyTorch NVRTC 12 DLL을 사용한다. Python 최적화 옵션 -O는 사용하지 않는다.
- ORBIT_VIDEO_CACHE는 기본값이 백엔드 루트의 .cache다. 실행 PC에서는 Orbit/.cache를 쓴다. 이 경로 내 loopmap-src에 facebookresearch/loopmap 커밋 551a64e4ec9ec6f1b6e22516589888ed719cee05와 해당 Python 의존성을 준비한다. loopmap에는 승인받은 facebook/loopmap의 model.safetensors, config.json, LICENSE를 둔다. 가중치와 토큰은 커밋하지 않는다.
- 캐시 안 sog 폴더에 npm install --ignore-scripts @playcanvas/splat-transform@3.13.1로 설치하고 node를 PATH 또는 sog/node.exe로 제공한다.
- ORBIT_VIDEO_SCOPE는 off, local(기본), research(비상업 연구 데모 공개) 중 하나다. 환경 변수가 없으면 캐시의 loopmap/scope.txt를 읽는다. 설정 변경 뒤 서버를 재시작한다.
- MP4/MOV 최대 200 MiB, 61초 미만. 프록시의 업로드 제한이 우선한다. 최대 48장을 추출해 LoopMap으로 카메라와 깊이를 복원하고 등방성 Gaussian 3,000회 최적화 후 SOG v2를 반환한다. 움직임이 거의 없거나 빠르게 회전하는 영상은 실패할 수 있다.
- GPU 하나에서 사진과 영상을 순차 실행한다. 대기 중인 영상은 최대 2건이다. 영상 처리 직전 사진 모델을 해제하고 다음 사진 요청 때 다시 로드한다. 영상 원본과 작업용 PLY는 처리 후 정리하며 결과는 사진과 같이 1시간 뒤 만료된다.
