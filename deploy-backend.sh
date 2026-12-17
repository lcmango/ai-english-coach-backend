#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
name=popcorn-backend
# 前端通过 Docker DNS 访问 popcorn-backend:8000，宿主机仅由前端发布 80。
network=popcorn-web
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
  init     首次创建 backend.env，隐藏输入数据库地址
  deploy   加载镜像并更新容器（默认）
  load     仅从 $archive 加载镜像
  start    启动已有容器，首次运行时用本地镜像创建
  stop     停止容器
  restart  重启已有容器
  rm       停止并删除当前后端容器
  rmi      删除本地 ${image}，保留 tar 包
  logs     持续查看日志，按 Ctrl+C 退出
  status   查看容器状态、端口及镜像
  db-check 只读检查当前后端数据库配置、连接及老师表
HELP
}

init_config() {
    local url secret
    if [[ -e backend.env || -L backend.env ]]; then
        log "backend.env 已存在，保留原配置。需要修改时使用 sudoedit backend.env"
        return 1
    fi
    # 禁止回显或将密码作为外部命令参数，保留 URL 中的特殊字符。
    set +x
    IFS= read -rs -p "请粘贴 PostgreSQL URL 或 DATABASE_URL= 整行（输入隐藏），然后回车：" url
    echo >&2
    # 只移除配置行的包装，禁止执行输入中的 Shell 表达式。
    url="${url#"${url%%[![:space:]]*}"}"
    url="${url%"${url##*[![:space:]]}"}"
    if [[ $url =~ ^DATABASE_URL[[:space:]]*=[[:space:]]*(.*)$ ]]; then
        url=${BASH_REMATCH[1]}
    fi
    case "$url" in
        \"*\"|\'*\') url=${url:1:${#url}-2} ;;
    esac
    # app/database.py 会统一切换到 psycopg，本地配置也可能标注 asyncpg。
    if [[ ! "$url" =~ ^(postgres|postgresql)(\+(psycopg|asyncpg))?://[^[:space:]]+$ ]]; then
        log "请检查地址是否以 postgresql:// 或 postgresql+asyncpg:// 等开头，且没有未编码的空格"
        return 1
    fi
    secret=$(openssl rand -hex 32)
    umask 077
    # 原子发布配置，首次初始化中断时清理临时文件。
    temp_config=$(mktemp ./backend.env.XXXXXXXX)
    trap 'rm -f -- "$temp_config"' EXIT
    printf 'DATABASE_URL=%s\nAUTH_CODE_SECRET=%s\nAUTH_DEV_MODE=false\nAUTH_COOKIE_SECURE=true\n' "$url" "$secret" > "$temp_config"
    ln -T "$temp_config" backend.env
    log "已保存 backend.env（权限 600），执行 sudo bash $script deploy 生效"
}

require_config() {
    if [[ ! -f backend.env || -L backend.env ]]; then
        log "缺少 backend.env，请先执行 sudo bash $script init"
        return 1
    fi
    if [[ $(stat -c '%u:%a' backend.env) != 0:600 ]]; then
        log "请执行 sudo chown root:root backend.env && sudo chmod 600 backend.env"
        return 1
    fi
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

ensure_network() {
    # 前后端可以独立首次部署。并发创建时，以最终能查到网络为准。
    docker network inspect "$network" >/dev/null 2>&1 && return 0
    log "创建共享网络 $network"
    docker network create "$network" >/dev/null || docker network inspect "$network" >/dev/null
}

check_database() {
    # 只输出错误类型，避免在终端打印连接串和密码。
    docker "$@" python - <<'PY'
from app.config import get_settings
from app.database import get_engine

if not get_settings().database_url:
    raise SystemExit("缺少 DATABASE_URL，请配置 backend.env 并重新部署")
try:
    with get_engine().connect() as connection:
        connection.exec_driver_sql("SELECT 1")
        print("PostgreSQL 连接成功")
        from sqlalchemy import select
        from app.models.tutor import Tutor
        connection.execute(select(Tutor).limit(0))
        print("老师表查询通过")
except Exception as error:
    raise SystemExit(f"数据库检查失败：{type(error).__name__}") from None
PY
}

wait_ready() {
    local attempt
    for attempt in {1..30}; do
        log "健康检查 $attempt/30，容器内访问 /health"
        # 在目标容器内探测，避免宿主机上的其他进程导致误判。
        if docker exec "$name" python -c \
            'from urllib.request import urlopen; urlopen("http://127.0.0.1:8000/health", timeout=2).close()' >/dev/null 2>&1; then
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
    require_config
    ensure_network
    if docker container inspect "$backup" >/dev/null 2>&1; then
        log "检测到上次保留的 ${backup}，请先执行 sudo bash $script status 检查"
        return 1
    fi
    step "[2/6] 加载后端镜像"
    load_image
    # 先用新镜像只读检查远程库，连接或表结构异常时旧容器继续服务。
    step "验证远程数据库和老师表"
    check_database run --rm -i --network "$network" --env-file ./backend.env -e PGCONNECT_TIMEOUT=8 "$image"
    step "[3/6] 创建新容器，加入网络 $network"
    candidate=$(docker create --restart unless-stopped --network "$network" --env-file ./backend.env "$image")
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
    log "后端就绪，前端代理地址 http://$name:8000，文档路径 /docs"
}

if (( $# > 1 )); then usage; exit 2; fi
case "$action" in
    db-check) check_database exec -i "$name"; exit 0 ;;
    help|-h|--help) usage; exit 0 ;;
    logs) log "查看最近 100 行并跟踪日志，按 Ctrl+C 退出"; exec docker logs --tail 100 -f "$name" ;;
    status)
        log "后端容器及备份容器"
        docker ps -a --filter "name=^/${name}(-previous)?$"
        log "本地后端镜像"
        docker image ls "$name"
        exit 0 ;;
    init|deploy|load|start|stop|restart|rm|rmi) ;;
    *) usage; exit 2 ;;
esac

# 仅互斥修改操作，部署期间仍可从另一个终端查看状态和日志。
trap 'if (( $? != 0 )); then log "操作失败，当前阶段：$stage"; fi' EXIT
exec 9> .deploy.lock
flock -n 9 || { log "已有操作正在执行，请稍后重试"; exit 1; }
if [[ "$action" == init ]]; then
    if (( EUID != 0 )); then log "请使用 sudo bash $script init"; exit 1; fi
    init_config
    exit 0
fi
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
            require_config
            ensure_network
            docker run --pull never -d --name "$name" --restart unless-stopped --network "$network" --env-file ./backend.env "$image" >/dev/null
        fi
        wait_ready ;;
    stop) step "停止 $name"; docker stop "$name" >/dev/null ;;
    restart) step "重启 $name"; docker restart "$name" >/dev/null; wait_ready ;;
    rm) step "停止并删除 $name"; docker stop "$name" >/dev/null; docker rm "$name" >/dev/null ;;
    rmi) step "删除镜像 $image"; docker image rm "$image" ;;
esac
log "$stage 完成"
