#!/bin/bash

# 2. Docker 데몬 시작 (백그라운드)
# - host 설정을 통해 내부 socket과 외부 TCP 포트(2375) 모두 엽니다.
dockerd --host=unix:///var/run/docker.sock --host=tcp://0.0.0.0:2375 &

# 3. Docker가 완전히 켜질 때까지 잠시 대기
echo "Waiting for Docker daemon to start..."
while (! docker stats --no-stream > /dev/null 2>&1); do
  # Docker가 아직 안 켜졌으면 1초 대기
  sleep 1
done
echo "Docker daemon started!"

# 4. HDFS — FED_HDFS_AUTOSTART=1일 때만 사일로 안에 hdfs-siloN(NameNode·DataNode)을 띄운다.
#    이미지 apache/hadoop:3은 docker load로 미리 넣어 둔다. 뜨지 않으면 경고만 남긴다.
# 컨테이너 이름에서 silo 번호를 얻는다 (예: silo-1 -> 1). 환경 변수가 있으면 그것을 쓴다.
CONTAINER_NAME="${HOSTNAME:-$(hostname)}"
if [[ -z "$SILO_NUM" ]] && [[ "$CONTAINER_NAME" =~ silo-([0-9]+) ]]; then
    SILO_NUM="${BASH_REMATCH[1]}"
fi
export SILO_NUM
HDFS_COMPOSE="/usr/local/bin/compose.hdfs.yaml"
if [ "${FED_HDFS_AUTOSTART:-0}" = "1" ] && [ -f "$HDFS_COMPOSE" ]; then
    compose="docker-compose"
    docker compose version > /dev/null 2>&1 && compose="docker compose"
    $compose -f "$HDFS_COMPOSE" up -d || echo "Warning: HDFS did not start for silo-${SILO_NUM}" >&2
fi

# 5. 컨테이너가 꺼지지 않도록 무한 대기 (Tail logs)
tail -f /dev/null