#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -f ".env" ]; then
  echo "[ERROR] 未找到 .env 文件。请先执行："
  echo "  cp .env.example .env && vim .env"
  exit 1
fi

# 加载环境变量并校验必填项
set -a
# shellcheck disable=SC1091
source .env
set +a

if [ -z "${MATRIX_DOMAIN:-}" ] || [ "${MATRIX_DOMAIN}" = "chat.example.com" ]; then
  echo "[ERROR] 请先在 .env 中将 MATRIX_DOMAIN 修改为你的真实域名。"
  exit 1
fi

if [ -z "${REGISTRATION_TOKEN:-}" ] || [ "${REGISTRATION_TOKEN}" = "CHANGE_ME_TO_A_STRONG_RANDOM_TOKEN" ]; then
  echo "[ERROR] 请先在 .env 中将 REGISTRATION_TOKEN 修改为高强度随机口令。"
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] 未检测到 docker，请先安装 Docker 和 Docker Compose 插件。"
  exit 1
fi

echo "[INFO] 正在启动 Matrix Agent Hub Homeserver (${MATRIX_DOMAIN})..."
docker compose up -d

echo ""
echo "[OK] 启动完成！请检查："
echo "  1. 云服务器安全组已放行 TCP 80 / 443（如开启联邦需放行 8448）"
echo "  2. 验证服务状态：curl -s https://${MATRIX_DOMAIN}/_matrix/client/versions"
echo "  3. 查看实时日志：docker compose logs -f"
