#!/usr/bin/env bash
# 智枢一键部署（Linux + systemd）。幂等：重复运行不覆盖令牌/数据/环境文件。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${LATTICE_DATA_DIR:-/var/lib/lattice}"
ENV_FILE="${LATTICE_ENV_FILE:-/etc/lattice/lattice.env}"
PUBLIC_ORIGIN="${LATTICE_PUBLIC_ORIGIN:-}"
PORT="${LATTICE_PORT:-37331}"
python3 - <<'PY'
import sys
if sys.version_info < (3, 12):
    raise SystemExit("需要 Python 3.12 或更高版本")
PY
id lattice >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin lattice || true
mkdir -p "$DATA_DIR" /var/log/lattice "$(dirname "$ENV_FILE")"
if [ ! -x "$ROOT/.venv/bin/python" ]; then python3 -m venv "$ROOT/.venv"; fi
"$ROOT/.venv/bin/python" -m pip install -q -r "$ROOT/Lattice/requirements.txt"
FIRST=0
if [ ! -f "$ENV_FILE" ]; then
  FIRST=1
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  umask 077
  {
    echo "LATTICE_HOST=127.0.0.1"
    echo "LATTICE_PORT=$PORT"
    [ -n "$PUBLIC_ORIGIN" ] && echo "LATTICE_PUBLIC_ORIGIN=$PUBLIC_ORIGIN"
    echo "LATTICE_ADMIN_TOKEN=$TOKEN"
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "管理员令牌（只显示这一次，请保存）：$TOKEN"
else
  echo "环境文件已存在，保留原令牌与配置：$ENV_FILE"
fi
if command -v systemctl >/dev/null 2>&1; then
  sed -e "s|/opt/lattice|$ROOT|g" -e "s|/var/lib/lattice|$DATA_DIR|g" \
      -e "s|/etc/lattice/lattice.env|$ENV_FILE|g" \
      "$ROOT/deploy/lattice.service" > /etc/systemd/system/lattice.service
  systemctl daemon-reload
  systemctl enable --now lattice || systemctl restart lattice
  echo "已通过 systemd 启动。日志：journalctl -u lattice -f"
else
  echo "未检测到 systemd（容器环境）：请用 watchdog 循环守护，见 README 服务器部署章节。"
  echo "手动启动：set -a; . $ENV_FILE; set +a; $ROOT/.venv/bin/python -u $ROOT/Lattice/app.py --data $DATA_DIR --init-data"
fi
echo "访问地址：${PUBLIC_ORIGIN:-http://127.0.0.1:$PORT}/ （用管理员令牌进入）"
