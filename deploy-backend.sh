#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
name=popcorn-backend
backup="$name-previous"
archive="$name.tar"
image="$name:latest"
action=${1:-deploy}
script=${0##*/}
stage="初始化"

log() {
    printf '[%s +%ss] %s\n' "$(date +%T)" "$SECONDS" "$*" >&2
}

step() {
    stage="$*"
    log "$stage"
}

usage() {
    cat <<HELP
用法：sudo bash $script [命令]
  deploy   加载镜像并更新容器（默认）
  load     仅从 $archive 加载镜像
  start    启动已有容器，首次运行时用本地镜像创建
  stop     停止容器
  restart  重启已有容器
  rm       停止并删除当前后端容器
  rmi      删除本地 ${image}，保留 tar 包
  logs     持续查看日志，按 Ctrl+C 退出
  status   查看容器状态、端口及镜像
HELP
}

load_image() {
    local loaded
    if [[ ! -s "$archive" ]]; then
        log "找不到镜像包或文件为空：$PWD/$archive"
        return 1
    fi
    log "正在导入 ${archive}，请等待 Docker 完成加载"
    loaded=$(docker image load -i "$archive")
    if ! grep -Fxq "Loaded image: $image" <<< "$loaded"; then
        log "未找到目标镜像 ${image}，Docker 返回：$loaded"
        return 1
    fi
    log "已加载 $image"
}

wait_ready() {
    local attempt
    for attempt in {1..30}; do
        log "健康检查 $attempt/30，访问 http://127.0.0.1:8000/health"
        if curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null 2>&1; then
            log "健康检查通过"
            return 0
        fi
        sleep 1
    done
    log "健康检查超时，可执行 sudo bash $script logs 查看日志"
    return 1
}

# 用容器 ID 清理候选实例，避免误删已经恢复原名的旧实例。
rollback() {
    trap - EXIT ERR
    log "部署中断于「${stage}」，输出新容器最近 30 行日志并清理"
    docker logs --tail 30 "$candidate" >&2 || true
    docker rm -f "$candidate" >/dev/null || log "清理失败，请检查容器 $candidate"
    if docker container inspect "$backup" >/dev/null 2>&1; then
        log "正在恢复旧容器 $backup"
        docker rename "$backup" "$name"
        if [[ "$running" == true ]]; then
            docker start "$name" >/dev/null
            wait_ready
        fi
        log "已恢复旧容器及原运行状态"
    fi
}

deploy() {
    step "[1/6] 检查部署环境"
    command -v curl >/dev/null
    if docker container inspect "$backup" >/dev/null 2>&1; then
        log "检测到上次保留的 ${backup}，请先执行 sudo bash $script status 检查"
        return 1
    fi
    step "[2/6] 加载后端镜像"
    load_image
    step "[3/6] 创建新容器，映射端口 8000:8000"
    candidate=$(docker create --restart unless-stopped -p 8000:8000 "$image")
    trap rollback EXIT
    trap 'exit 1' INT TERM HUP

    step "[4/6] 检查旧容器"
    if running=$(docker container inspect -f '{{.State.Running}}' "$name" 2>/dev/null); then
        log "将旧容器保留为 $backup 并停止服务"
        docker rename "$name" "$backup"
        docker stop "$backup" >/dev/null
    else
        log "首次部署，跳过旧容器处理"
    fi
    step "[5/6] 启动新容器并等待 API 就绪"
    docker rename "$candidate" "$name"
    docker start "$name" >/dev/null
    wait_ready

    # 服务已就绪，清理旧容器失败时也保留新服务。
    trap - EXIT INT TERM HUP
    step "[6/6] 清理旧容器"
    if docker container inspect "$backup" >/dev/null 2>&1; then
        docker rm "$backup" >/dev/null
        log "已删除 $backup"
    fi
    log "部署成功，接口文档 http://54.169.206.198:8000/docs"
}

if (( $# > 1 )); then usage; exit 2; fi
case "$action" in
    help|-h|--help) usage; exit 0 ;;
    logs) log "查看最近 100 行并跟踪日志，按 Ctrl+C 退出"; exec docker logs --tail 100 -f "$name" ;;
    status)
        log "后端容器及备份容器"
        docker ps -a --filter "name=^/${name}(-previous)?$"
        log "本地后端镜像"
        docker image ls "$name"
        exit 0 ;;
    deploy|load|start|stop|restart|rm|rmi) ;;
    *) usage; exit 2 ;;
esac

# 仅互斥修改操作，部署期间仍可从另一个终端查看状态和日志。
trap 'if (( $? != 0 )); then log "操作失败，当前阶段：$stage"; fi' EXIT
exec 9> .deploy.lock
flock -n 9 || { log "已有操作正在执行，请稍后重试"; exit 1; }
step "检查 Docker 服务与权限"
docker info >/dev/null
case "$action" in
    deploy) deploy; exit 0 ;;
    load) step "加载镜像"; load_image ;;
    start)
        step "启动 $name"
        if docker container inspect "$name" >/dev/null 2>&1; then
            docker start "$name" >/dev/null
        else
            log "正在使用 $image 创建容器"
            docker run --pull never -d --name "$name" --restart unless-stopped -p 8000:8000 "$image" >/dev/null
        fi
        wait_ready ;;
    stop) step "停止 $name"; docker stop "$name" >/dev/null ;;
    restart) step "重启 $name"; docker restart "$name" >/dev/null; wait_ready ;;
    rm) step "停止并删除 $name"; docker stop "$name" >/dev/null; docker rm "$name" >/dev/null ;;
    rmi) step "删除镜像 $image"; docker image rm "$image" ;;
esac
log "$stage 完成"
