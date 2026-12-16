#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
image="popcorn-backend:latest"
archive="popcorn-backend.tar"

# 固定 Ubuntu 服务器架构，在 Apple 芯片的 Mac 上也能直接构建。
docker build --platform linux/amd64 -t "$image" .

# 导出成功后再替换旧包，避免中断时留下不完整的 tar 文件。
temp_file=$(mktemp "./${archive}.XXXXXX")
trap 'rm -f "$temp_file"' EXIT
docker image save -o "$temp_file" "$image"
mv -f "$temp_file" "$archive"
echo "已导出 $PWD/$archive"
