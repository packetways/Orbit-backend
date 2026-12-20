# Orbit Backend

Django와 Waitress로 사진 업로드, IDOL GPU 작업 대기열, 진행 상태, PLY 뷰어, GLB·STL 다운로드와 유사 물체 추천 API를 제공한다.

## Windows에서 실행

이 저장소와 [Orbit](https://github.com/packetways/Orbit)을 같은 상위 폴더에 둔다. 프론트와 모델 구현은 Orbit에서 직접 불러온다. 검증한 Orbit 커밋은 ca8939447fa748fe2baa6fbb7d7745a208c45ea1이다.

    git clone --recursive https://github.com/packetways/Orbit.git ../Orbit
    $env:ORBIT_ASSETS = "D:\OrbitAssets"
    $env:ORBIT_PYTHON = "C:\ai\ComfyUI_windows_portable\python_embeded\python.exe"
    & $env:ORBIT_PYTHON -m pip install --target .cache/web -r backend/requirements.txt
    & $env:ORBIT_PYTHON backend/engine.py
    .\backend\start.ps1

기존 Orbit이 있으면 clone을 생략한다. 경로가 다르면 ORBIT_ROOT를 Orbit 폴더로 지정한다. GPU 환경과 가중치 구성은 [실행 안내](backend/README.md)를 참고한다. 가중치와 사용자 파일은 포함하지 않는다.

http://127.0.0.1:8797/app/ 에 접속한다. API 검사는 별도 PowerShell에서 실행한다.

    python ../Orbit/frontend/mock/check.py --real --base http://127.0.0.1:8797

로컬 시연 전용이며 인터넷 공개 전에 인증, 파일 접근 제어와 보관 정책이 필요하다.
