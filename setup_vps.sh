#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/stock-radar"
REPO_URL="https://github.com/ndahash-rgb/stock-radar.git"
RUN_USER="${SUDO_USER:-$USER}"

echo "============================================================"
echo "🚀 تأسيس سيرفر رادار الأسهم الدائم (US-East VPS • Elite v4)"
echo "============================================================"

export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip git curl sqlite3 ca-certificates tzdata nano

sudo mkdir -p "$APP_DIR"
sudo chown -R "$RUN_USER":"$RUN_USER" "$APP_DIR"

# إذا تم تشغيل السكربت من داخل مجلد يحتوي الملفات ننسخها، وإلا نسحبها تلقائياً من مستودع GitHub
if [ -f "./scanner.py" ] && [ -f "./radar_daemon.py" ]; then
  echo "📦 نسخ ملفات المحرك المحلية إلى $APP_DIR ..."
  cp -f ./scanner.py ./radar_daemon.py ./requirements.txt "$APP_DIR/"
  [ -f "./data.json" ] && [ ! -f "$APP_DIR/data.json" ] && cp -f ./data.json "$APP_DIR/"
else
  echo "🌐 سحب أحدث نسخة من مستودع $REPO_URL ..."
  TMP_CLONE="$(mktemp -d)"
  git clone --depth 1 "$REPO_URL" "$TMP_CLONE"
  cp -f "$TMP_CLONE/scanner.py" "$TMP_CLONE/radar_daemon.py" "$TMP_CLONE/requirements.txt" "$APP_DIR/"
  [ -f "$TMP_CLONE/data.json" ] && [ ! -f "$APP_DIR/data.json" ] && cp -f "$TMP_CLONE/data.json" "$APP_DIR/"
  rm -rf "$TMP_CLONE"
fi

cd "$APP_DIR"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install --no-cache-dir -r "$APP_DIR/requirements.txt"

if [ ! -f "$APP_DIR/.env" ]; then
cat << 'EOF' > "$APP_DIR/.env"
# مفاتيح البيانات اللحظية ومعرّف SEC EDGAR (ضع بريدك هنا بدل الكود)
POLYGON_API_KEY=PUT_YOUR_POLYGON_OR_MASSIVE_KEY_HERE
FINVIZ_API_KEY=PUT_YOUR_FINVIZ_ELITE_KEY_HERE
TWELVEDATA_API_KEY=
SEC_USER_AGENT="StockRadar/5.2 (PUT_YOUR_EMAIL_HERE)"

# مزامنة لوحة GitHub Pages تلقائياً
GITHUB_TOKEN=PUT_YOUR_GITHUB_PAT_HERE
GITHUB_REPO=ndahash-rgb/stock-radar
GITHUB_BRANCH=main
# حد GitHub Pages المرن 10 بناءات/ساعة: دفع دوري كل 7 دقائق وسقف 9 دفعات بالساعة
GITHUB_SYNC_SEC=420
GITHUB_MAX_PUSHES_PER_HOUR=9

# تنبيهات التليجرام الفورية
TELEGRAM_BOT_TOKEN=PUT_YOUR_TELEGRAM_BOT_TOKEN_HERE
TELEGRAM_CHAT_ID=PUT_YOUR_TELEGRAM_CHAT_ID_HERE

# إعدادات السرعة والبث اللحظي
SCAN_INTERVAL_SEC=60
HOT_PULSE_SEC=15
WEBSOCKET_ENABLED=1
RADAR_DB_PATH=/opt/stock-radar/radar.db
RADAR_JSON_PATH=/opt/stock-radar/data.json
PORT=8080
EOF
chmod 600 "$APP_DIR/.env"
chown "$RUN_USER":"$RUN_USER" "$APP_DIR/.env"
fi

# إنشاء أداة التحكم المختصرة في النظام: radar-ctl
sudo tee /usr/local/bin/radar-ctl > /dev/null << 'EOF'
#!/usr/bin/env bash
case "${1:-status}" in
  status)  sudo systemctl status stock-radar --no-pager ;;
  logs)    sudo journalctl -u stock-radar -f ;;
  restart) sudo systemctl restart stock-radar && echo "✅ تم إعادة تشغيل المحرك بنجاح" ;;
  stop)    sudo systemctl stop stock-radar && echo "⏹️ تم إيقاف المحرك" ;;
  env)     sudo nano /opt/stock-radar/.env && sudo systemctl restart stock-radar && echo "✅ تم حفظ المفاتيح وإعادة تشغيل المحرك" ;;
  health)  curl -s http://127.0.0.1:8080 | python3 -m json.tool ;;
  trades)  sqlite3 -header -column /opt/stock-radar/radar.db "SELECT side, symbol, track, signal_price, current_price, max_pct, status, closed FROM trades ORDER BY updated_at DESC LIMIT 20;" ;;
  *)       echo "Usage: radar-ctl {status|logs|restart|stop|env|health|trades}" ;;
esac
EOF
sudo chmod +x /usr/local/bin/radar-ctl

# إعداد خدمة systemd الدائمة مع إعادة التشغيل التلقائي والإغلاق الآمن
sudo tee /etc/systemd/system/stock-radar.service > /dev/null << EOF
[Unit]
Description=Stock Radar Elite v4 Dedicated US-East Engine (SQLite WAL + WebSockets + 15s/60s Hybrid)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/radar_daemon.py
Restart=always
RestartSec=4
KillSignal=SIGTERM
TimeoutStopSec=75
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable stock-radar.service
sudo systemctl restart stock-radar.service

echo ""
echo "✅ اكتمل تأسيس السيرفر وتفعيل خدمة systemd بنجاح!"
echo "🔑 لإدخال مفاتيحك وتشغيل البث فوراً اكتب الأمر:"
echo "   radar-ctl env"
echo "📡 لمتابعة البث اللحظي:"
echo "   radar-ctl logs"
echo "🩺 لفحص صحة المحرك وقاعدة SQLite:"
echo "   radar-ctl health"
