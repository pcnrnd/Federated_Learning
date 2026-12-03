# 런타임 통합 Runbook

사일로(DiD) → 연합 플랫폼(fed-platform) 순서로 기동하고, probe·대시보드·API Key를 검증한다.

## 1. 사전 조건

| 항목 | 확인 |
|---|---|
| Docker Desktop / dockerd | `docker version` |
| Git clone | `Federated_Learning` 저장소 |
| 포트 충돌 없음 | 8000(플랫폼). 사일로는 호스트 포트를 공개하지 않는다(SSH 없음, Docker API는 내부 전용, HDFS는 사일로 안 127.0.0.1 전용) |

## 2. 기동 순서

### Step 1 — 사일로 + `fed-net` 네트워크

```bash
cd silo
docker compose -f compose.silo.yaml up -d --build
```

- `silo-1` ~ `silo-3` privileged 컨테이너 기동
- 외부 네트워크 `fed-net` 생성 (대시보드·플랫폼이 join)

사일로는 호스트 포트를 공개하지 않는다. 각 사일로의 dockerd(TCP 2375)는 아래 내부 경로로만 닿는다.

| 대상 | 호스트에서 | 같은 `fed-net`의 컨테이너에서 |
|------|-----------|-------------------------------|
| 사일로 Docker API | `docker exec silo-1 docker ps` | `tcp://silo-1:2375` |

- `silo-2`·`silo-3`은 이름만 바꾼다.
- 사일로 안 HDFS(`FED_HDFS_AUTOSTART=1`일 때)는 사일로 안 127.0.0.1에만 열려 호스트·`fed-net`에서 닿지 않는다. 확인은 `docker exec`로 한다(Step 5).

### Step 2 — 연합 플랫폼 (fed-platform)

```bash
# 저장소 루트
docker compose -f compose.fed-platform.yaml up -d --build
```

환경 변수 (선택):

```bash
FED_API_KEY=<임의의-긴-키> FED_PLATFORM_PORT=8000 \
  docker compose -f compose.fed-platform.yaml up -d --build
```

- `./config` → 컨테이너 `/srv/config` 마운트 (YAML/SQLite 영속화)
- Docker socket 마운트는 패키징/배포 API 사용 시에만 주석 해제

### Step 3 — (선택) 노드 관리 대시보드

사일로 Docker 호스트 CRUD가 필요할 때만:

```bash
cd backup/node_management_v0,2
docker compose -f compose.dashboard.yaml up -d --build
# UI: http://localhost:8000  ← fed-platform과 포트 충돌 주의
```

fed-platform과 동시 운영 시 `FED_PLATFORM_PORT` 또는 dashboard 포트를 분리한다.

### Step 4 — 사일로 워커·수집기 (통합 기동 `platform/compose.yaml`)

`platform/compose.yaml`(백엔드 + silo-1~6)로 띄우면 워커가 따로 배포할 필요 없이 들어가 있다.

| 항목 | 방식 |
|---|---|
| 워커 `silo_worker.py` | `./backend/scripts` → `/opt/silo_scripts` 읽기 전용 마운트. 복사(`docker cp`) 불필요, 저장소 갱신 후 재기동만 하면 최신 |
| SDK | `./backend/silo_sdk` → `/opt/silo_sdk` 읽기 전용 마운트 (`PYTHONPATH=/opt`) |
| 수집기(monitor) | entrypoint가 기동 때 자동 시작(`FED_MONITOR_AUTOSTART=1`, 기본), 죽으면 10초 뒤 재기동. 로그 `/tmp/monitor.log` |
| 사일로 환경 | `FED_SILO_ID`(silo-N), `FED_CENTRAL`(http://fed-backend:8000), `FED_SILO_DATA_DIR`(/srv/silo-data, 로컬 원천 파일) |
| 수직 정렬 공유 키 | `FED_ALIGN_KEY` — `platform/.env`(권한 600, 저장소 밖)에 두고 사일로에만 전달. 백엔드에는 주지 않는다 |

```bash
# 정제 — 작업 번호 없이 내게 배정된 대기 샤드 처리
docker exec silo-1 python3 /opt/silo_scripts/silo_worker.py clean --central http://fed-backend:8000 --silo-id silo-1
# 정제 결과로 학습 기여 (레시피 지정)
docker exec silo-1 python3 /opt/silo_scripts/silo_worker.py train --central http://fed-backend:8000     --silo-id silo-1 --round-id <round_id> --recipe-name silo-hvc --recipe-version 1.0.0
# 사일로 간 수직 정렬 (컨테이너의 FED_ALIGN_KEY 사용)
docker exec silo-4 python3 /opt/silo_scripts/silo_worker.py align --central http://fed-backend:8000     --silo-id silo-4 --alignment-id a1 --recipe-name silo-hvc --recipe-version 1.0.0
```

E2E 드라이버(`scripts/e2e_phase1.py`·`e2e_phase2.py`)도 마운트된 워커를 쓴다. 리눅스 호스트에서는
`--distro ""`(기본)로 WSL 없이 docker를 바로 부른다.

### Step 5 — (선택) 사일로 HDFS

사일로마다 Docker-in-Docker 안에 HDFS 컨테이너 `hdfs-siloN` 1개를 띄운다. 구성 파일은
`platform/silo/compose.hdfs.yaml`이고, 사일로 이미지 빌드 때 사일로 안 `/usr/local/bin/compose.hdfs.yaml`로 들어간다.

| 항목 | 값 |
|---|---|
| 이미지 | `apache/hadoop:3` — 사일로 안에서 내려받지 않는다(`pull_policy: never`). 미리 `docker load`로 넣는다 |
| 구성 | 컨테이너 1개에 NameNode·DataNode, 데이터노드 1, 복제 1(`dfs.replication=1`) |
| 디스크 | 데이터 디렉터리 2개 `/hadoop/dn1/data`·`/hadoop/dn2/data`(사일로 안 named volume `hdfs_dn1`·`hdfs_dn2`), NameNode `/hadoop/nn/name`(`hdfs_nn`) |
| 메모리 상한 | 512m (NameNode `-Xmx160m`, DataNode `-Xmx112m`, SerialGC) |
| 주소 | 사일로 안 127.0.0.1만: RPC `8020`, WebHDFS `http://127.0.0.1:9870/webhdfs/v1`, DataNode `9864`·`9866`·`9867`. 호스트 포트 없음 |
| 켜는 스위치 | 사일로 환경 `FED_HDFS_AUTOSTART=1`일 때만 entrypoint가 기동한다(기본 0). 뜨지 않아도 수집기·정제·학습 워커는 그대로 기동 |
| 화면 구성 값 | 같은 스위치가 켜진 사일로의 수집기가 데이터노드·디스크·블록 수를 자원 샘플 `storage`로 보낸다. 재지 못한 값은 화면에 '-' |

켜기 (사일로 1곳씩, silo-1 예):

```bash
# 1) 이미지 반입 — 호스트에서 1회 저장해 사일로마다 넣는다
docker save apache/hadoop:3 -o /tmp/hadoop3.tar
docker exec -i silo-1 docker load < /tmp/hadoop3.tar
# 2) 사일로 안에서 올린다 (또는 FED_HDFS_AUTOSTART=1로 사일로를 다시 만든다)
docker exec -e SILO_NUM=1 silo-1 docker-compose -f /usr/local/bin/compose.hdfs.yaml up -d
# 3) 확인 — safe mode OFF, 살아 있는 데이터노드 1
docker exec silo-1 docker exec hdfs-silo1 hdfs dfsadmin -safemode get
docker exec silo-1 curl -s 'http://127.0.0.1:9870/jmx?qry=Hadoop:service=NameNode,name=FSNamesystemState' | grep NumLiveDataNodes
```

끄기:

```bash
docker exec -e SILO_NUM=1 silo-1 docker-compose -f /usr/local/bin/compose.hdfs.yaml stop   # 잠시 멈춤
docker exec -e SILO_NUM=1 silo-1 docker-compose -f /usr/local/bin/compose.hdfs.yaml down   # 내림 (-v 없이: 볼륨 유지)
```

되돌리기 (HDFS 없이 지금 동작으로):

1. 사일로 환경에서 `FED_HDFS_URL`(정제 출력의 HDFS 연결 주소)을 뺀다. 정제 출력은 사일로 볼륨 `/srv/silo-data`의 rows.json만 쓴다.
2. `FED_HDFS_AUTOSTART`를 빼거나 0으로 두고 위 `down`으로 내린다. `-v`를 붙이지 않아 `hdfs_nn`·`hdfs_dn1`·`hdfs_dn2` 볼륨은 남고, 다시 켜면 이어 쓴다.

## 3. 헬스체크

```bash
curl -s http://localhost:8000/healthz
curl -s http://localhost:8000/readyz | jq .
curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/dashboard
# → 200
```

`readyz` checks: `config_dir_exists`, `config_dir_writable`, `scheduler_running`.

API Key 활성화 시:

```bash
curl -s -H "X-FED-API-Key: $FED_API_KEY" http://localhost:8000/api/models
```

## 4. 데모 데이터 주입

```bash
cd app
python scripts/seed_demo.py --base-url http://localhost:8000
# API Key 사용 시 환경변수 또는 스크립트에 헤더 추가
```

브라우저: http://localhost:8000/dashboard

## 5. 수동 검증 체크리스트 (Docker 미사용 시)

Docker가 없거나 sandbox CI에서는 아래를 **로컬 uvicorn**으로 대체한다.

```bash
cd app
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests/test_runtime_operations.py tests/test_dashboard_e2e.py -q
uvicorn main:app --host 0.0.0.0 --port 8000
```

| # | 확인 | 명령/URL |
|---|---|---|
| 1 | probe | `GET /healthz`, `GET /readyz` |
| 2 | 대시보드 HTML | `GET /dashboard` |
| 3 | 통합 차트 API | `GET /api/dashboard?model_name=...` |
| 4 | API Key | `FED_API_KEY=<임의의-긴-키>` 후 401/200 |
| 5 | SQLite 백엔드 | `FED_STORAGE=sqlite uvicorn ...` |

## 6. 종료 순서

```bash
docker compose -f compose.fed-platform.yaml down
cd silo && docker compose -f compose.silo.yaml down
```

## 7. 트러블슈팅

| 증상 | 조치 |
|---|---|
| `readyz` 503 scheduler | uvicorn 재기동; lifespan에서 RoundScheduler start 확인 |
| fed-platform build 실패 | `app/Dockerfile` context가 repo 루트인지 확인 |
| 사일로 unreachable | `fed-net` 존재 여부: `docker network ls \| grep fed-net` |
| 배포 API 실패 | compose에 docker.sock 마운트 주석 해제 |

자세한 운영·백업·알림 임계값은 [operations.md](./operations.md) 참조.
