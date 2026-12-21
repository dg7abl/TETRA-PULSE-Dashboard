#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Run sudo bash install.sh'; exit 1; }
cd -- "$(dirname -- "$0")"
APP=/opt/tetra-pulse-addon
CONF=/etc/tetra-pulse-addon
UNIT=/etc/systemd/system/tetra-pulse-addon.service
for path in "$APP" "$CONF" "$UNIT"; do
  [[ ! -e "$path" && ! -L "$path" ]] || { echo "Already exists: $path. This fresh installer never overwrites an installation."; exit 1; }
done
command -v systemctl >/dev/null
/usr/bin/python3 -c 'import websocket' || { echo 'Install the Debian dependency: sudo apt install python3-websocket'; exit 1; }
/usr/bin/python3 - <<'PY'
import json,urllib.request
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
with op.open('http://127.0.0.1:8080/api/snapshot',timeout=5) as r:d=json.load(r)
if not isinstance(d.get('ms'),list) or not isinstance(d.get('calls'),list):raise SystemExit('Unsupported Nexus dashboard snapshot')
print('Nexus snapshot reachable. No Nexus configuration will be modified.')
PY
if getent passwd tetrapulseaddon >/dev/null || getent group tetrapulseaddon >/dev/null; then
   echo 'Dedicated account already exists; refusing to reuse it automatically.'; exit 1
fi
read -r -p 'Bind IPv4 address [127.0.0.1; LAN only if trusted]: ' BIND
BIND=${BIND:-127.0.0.1}
read -r -p 'Dashboard port [8082]: ' PORT
PORT=${PORT:-8082}
/usr/bin/python3 - "$BIND" "$PORT" <<'PY'
import ipaddress,socket,sys
ip=ipaddress.ip_address(sys.argv[1]);port=int(sys.argv[2])
if ip.version!=4 or ip.is_unspecified or ip.is_multicast or not(ip.is_private or ip.is_loopback) or not 1024<=port<=65535:raise SystemExit('Use a specific private IPv4 address and port 1024-65535.')
with socket.socket() as s:s.bind((str(ip),port))
PY
read -r -p 'Enable optional RadioID requests through Nexus (sends observed ISSIs to RadioID)? [y/N]: ' LOOKUP
read -r -p 'Enable optional SDS messenger for your own radios? [y/N]: ' MESSENGER
umask 077
TMP=$(mktemp -d)
CREATED=0
cleanup(){ code=$?; rm -rf -- "$TMP"; if [[ $code -ne 0 && $CREATED -eq 1 ]]; then echo 'Installation failed. Stopping only the add-on and removing its new application/config/unit.'; systemctl disable --now tetra-pulse-addon.service 2>/dev/null || true; rm -rf -- "$APP" "$CONF"; rm -f -- "$UNIT"; systemctl daemon-reload || true; echo 'The dedicated account may remain; review it before retrying.'; fi; }
trap cleanup EXIT
/usr/bin/python3 - "$TMP" "$BIND" "$PORT" "$LOOKUP" "$MESSENGER" <<'PY'
import getpass,hashlib,json,os,sys
from pathlib import Path
root=Path(sys.argv[1]);enabled=sys.argv[5].lower()=='y';allowed=[]
if enabled:
    with open('/dev/tty','r') as tty:
        print('Comma-separated ISSIs of your own authorised radios: ',end='',flush=True)
        allowed=sorted(set(int(x.strip()) for x in tty.readline().split(',')))
    if not 1<=len(allowed)<=20 or any(not 1<=x<16777215 for x in allowed):raise SystemExit('Invalid ISSI list.')
    password=getpass.getpass('Messenger password (min. 10 chars): ')
    if not 10<=len(password)<=128 or password!=getpass.getpass('Repeat: '):raise SystemExit('Passwords do not match or invalid length.')
else: password=os.urandom(32).hex()
salt=os.urandom(16);digest=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32)
(root/'settings.json').write_text(json.dumps({'bind':sys.argv[2],'port':int(sys.argv[3]),'radioid_lookup':sys.argv[4].lower()=='y'},indent=2))
(root/'messenger.json').write_text(json.dumps({'enabled':enabled,'allowed':allowed,'salt':salt.hex(),'hash':digest.hex()},indent=2))
PY
useradd --system --user-group --shell /usr/sbin/nologin --no-create-home tetrapulseaddon
CREATED=1
install -d -m 0755 "$APP" "$APP/static"
install -d -o root -g tetrapulseaddon -m 0750 "$CONF"
install -m 0644 server.py pulse_messenger.py "$APP/"
install -m 0644 static/index.html static/style.css static/app.js "$APP/static/"
install -o root -g tetrapulseaddon -m 0640 "$TMP/settings.json" "$TMP/messenger.json" "$CONF/"
install -m 0644 tetra-pulse-addon.service "$UNIT"
systemctl daemon-reload
systemctl enable --now tetra-pulse-addon.service
for _ in {1..10}; do
  if /usr/bin/python3 - "$BIND" "$PORT" <<'PY'
import json,sys,urllib.request
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with op.open('http://'+sys.argv[1]+':'+sys.argv[2]+'/api/pulse',timeout=2) as r:d=json.load(r)
    sys.exit(0 if d.get('online') else 1)
except Exception:sys.exit(1)
PY
  then
    echo "TETRA PULSE ready on http://$BIND:$PORT/"
    echo 'Only tetra-pulse-addon.service was started. No RF test or Nexus restart was performed.'
    exit 0
  fi
  sleep 2
done
echo 'Add-on self-test failed; rolling back new files.';exit 1
