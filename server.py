#!/usr/bin/env python3
"""TETRA PULSE: independent local Nexus-BS integration (no RF device access)."""
import collections
import csv
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from urllib.parse import urlsplit
import pulse_messenger

ROOT = Path(__file__).resolve().parent
CONF = Path(os.environ.get('PULSE_CONFIG_DIR', '/etc/tetra-pulse-addon'))
SETTINGS = json.loads((CONF/'settings.json').read_text())
UPSTREAM = 'http://127.0.0.1:8080'
BIND = SETTINGS.get('bind', '127.0.0.1')
PORT = int(SETTINGS.get('port', 8082))
LOCK = threading.Lock()
DATA = {'online':False, 'updated':None, 'radios':[], 'calls':[], 'heard':[], 'sds':[]}
SDS = collections.deque(maxlen=50)
SEEN = collections.OrderedDict()
COUNTS = {'warnings':0, 'errors':0}
NAMES = {}
NAME_RETRY = {}
CONNECTED = None
SERVICE = {}
SYSTEM = {}
LAST_SLOW = 0
STARTED = time.time()
SDS_RE = re.compile(r'sending SDS\b.*?\bsrc=(\d+)\s+dst=(\d+)\s+type=(\d+)\s+(\d+) bits')
HTTP = build_opener(ProxyHandler({}))


def fetch(path):
    with HTTP.open(UPSTREAM+path,timeout=4) as res:
        raw=res.read(6_000_001)
        if len(raw)>6_000_000: raise ValueError('oversized upstream response')
        data=json.loads(raw)
        if not isinstance(data,dict): raise ValueError('not an object')
        return data


def take(obj, keys):
    return {k:obj[k] for k in keys.split() if k in obj} if isinstance(obj,dict) else {}


def read_csv(name, idkey, fields):
    result={}
    try:
        with (CONF/name).open(encoding='utf-8-sig',newline='') as stream:
            for row in csv.DictReader(stream):
                try:
                    i=int(row[idkey]); assert 0<i<16777215
                    result[i]={k:(row.get(k) or '')[:100] for k in fields}
                except (KeyError,ValueError,TypeError,AssertionError): continue
    except OSError: pass
    return result


def enrich(radios, heard, calls):
    # CSV overrides are local. Automatic RadioID lookups are explicit opt-in.
    locals_=read_csv('contacts.csv','issi',['callsign','name'])
    groups=read_csv('talkgroups.csv','tg',['name'])
    ids={r.get('issi') for r in radios+heard}
    ids.update(c.get(k) for c in calls for k in ('caller_issi','called_issi','active_speaker'))
    if SETTINGS.get('radioid_lookup',False):
        now=time.monotonic()
        for i in sorted(x for x in ids if type(x) is int and 0<x<16777215):
            if i in locals_ or i in NAMES or NAME_RETRY.get(i,0)>now: continue
            NAME_RETRY[i]=now+60
            try:
                r=fetch('/api/radioid?id='+str(i))
                if r.get('ok') and (r.get('callsign') or r.get('name')):
                    NAMES[i]=take(r,'callsign name')
            except Exception: pass
            break # limited to one lookup per poll
    if len(NAMES)>5000: NAMES.clear()
    if len(NAME_RETRY)>5000: NAME_RETRY.clear()
    return {str(i):locals_.get(i,NAMES.get(i,{})) for i in ids if type(i) is int}, groups


def log_info(snapshot):
    rows=snapshot.get('log',snapshot.get('logs'))
    if not isinstance(rows,list): return False
    for row in rows[-500:]:
        if not isinstance(row,dict): continue
        msg=row.get('msg',''); level=str(row.get('level','')).upper(); ts=str(row.get('ts',''))[:20]
        if not isinstance(msg,str) or len(msg)>8192: continue
        key=hashlib.sha256((ts+'|'+level+'|'+msg).encode('utf-8','replace')).digest()
        if key in SEEN: continue
        SEEN[key]=None
        if len(SEEN)>5000:SEEN.popitem(last=False)
        if level in ('ERROR','ERR') or re.search(r'\bERROR\s+\[',msg): COUNTS['errors']+=1
        elif level in ('WARN','WARNING') or re.search(r'\bWARN\s+\[',msg): COUNTS['warnings']+=1
        m=SDS_RE.search(msg)
        if m:
            src,dst,kind,bits=map(int,m.groups())
            SDS.appendleft({'ts':ts,'src':src,'dst':dst,'type':kind,'bits':bits,'gps_candidate':kind==3 and bits==84 and dst in (9999,200999)})
    return True


def slow():
    global LAST_SLOW,SYSTEM,SERVICE
    now=time.monotonic()
    if now-LAST_SLOW<15 and LAST_SLOW: return
    LAST_SLOW=now
    try: SYSTEM=take(fetch('/api/system'),'product_version sdr_name bs_uptime_secs host_uptime_secs cpu_pct cpu_temp_c ram_used_mb ram_total_mb')
    except Exception: SYSTEM={}
    try:
        result=subprocess.run(['systemctl','show','nexus-bs.service','-p','ActiveState','-p','NRestarts'],capture_output=True,text=True,timeout=2,check=True)
        vals=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
        SERVICE={'active':vals.get('ActiveState')=='active','restarts':int(vals['NRestarts'])}
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):SERVICE={}


def collect_once():
    global CONNECTED
    slow()
    snapshot=fetch('/api/snapshot')
    if not isinstance(snapshot.get('ms'),list) or not isinstance(snapshot.get('calls'),list): raise ValueError('unexpected Nexus snapshot')
    try: site=fetch('/api/site')
    except Exception: site={}
    now=time.time()
    brew=snapshot.get('brew_online') is True
    if brew and CONNECTED is None:CONNECTED=now
    elif not brew:CONNECTED=None
    radios=[take(r,'issi groups rssi_dbfs registered_at last_seen_secs_ago') for r in snapshot['ms'] if isinstance(r,dict) and type(r.get('issi')) is int]
    calls=[take(c,'call_id call_type gssi caller_issi called_issi active_speaker started_secs_ago simplex ts secondary_ts') for c in snapshot['calls'] if isinstance(c,dict)]
    heard=[take(r,'ts issi activity dest') for r in snapshot.get('last_heard',[])[:100] if isinstance(r,dict)] if isinstance(snapshot.get('last_heard'),list) else []
    names,groups=enrich(radios,heard,calls)
    conf=site.get('config') or {}; conf=conf if isinstance(conf,dict) else {}
    cell=take(conf.get('cell'),'derived_dl_hz derived_ul_hz duplex_spacing_hz location_area colour_code main_carrier')
    network=take(conf.get('network'),'mcc mnc')
    soapy=take(conf.get('soapy'),'tx_hz rx_hz frequency_match')
    slots=[take(t,'ts role state secondary') for t in site.get('timeslots',[]) if isinstance(t,dict)] if isinstance(site.get('timeslots'),list) else []
    logs=log_info(snapshot)
    return {'online':True,'updated':now,'brew':brew,'brew_since_observed':CONNECTED,'radios':radios,'calls':calls,'heard':heard,'names':names,'groups':groups,'system':SYSTEM,'system_observed_at':now-(time.monotonic()-LAST_SLOW),'service':SERVICE,'cell':cell,'network':network,'soapy':soapy,'slots':slots,'rf_control':take(conf.get('rf_control'),'carrier_inhibited carrier_state'),'sds':list(SDS),'logs_available':logs,'counts':dict(COUNTS),'observed_since':STARTED,'messenger':bool(pulse_messenger.CONFIG.get('enabled')),'allowed':sorted(pulse_messenger.ALLOWED)}


def poll():
    global DATA,CONNECTED
    while True:
        try: d=collect_once()
        except Exception:
            CONNECTED=None
            d={'online':False,'updated':time.time(),'radios':[],'calls':[],'heard':[],'sds':[],'service':SERVICE,'system':SYSTEM,'messenger':False}
        with LOCK: DATA=d
        time.sleep(3)


@pulse_messenger.install_handler
class Handler(BaseHTTPRequestHandler):
    def respond(self,status,raw,ctype):
        self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/api/pulse':
            with LOCK: raw=json.dumps(DATA,ensure_ascii=False).encode()
            return self.respond(200,raw,'application/json; charset=utf-8')
        assets={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','application/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}
        if path not in assets:return self.send_error(404)
        name,ctype=assets[path];return self.respond(200,(ROOT/'static'/name).read_bytes(),ctype)
    def log_message(self, fmt,*args):
        # Never log message bodies, query data or credentials.
        pass


if __name__=='__main__':
    ip=ipaddress.ip_address(BIND)
    if ip.version!=4 or ip.is_unspecified or ip.is_multicast or not (ip.is_loopback or ip.is_private): raise SystemExit('Choose a specific private IPv4 address.')
    threading.Thread(target=poll,daemon=True).start()
    print(f'TETRA PULSE listening on {BIND}:{PORT}',flush=True)
    ThreadingHTTPServer((BIND,PORT),Handler).serve_forever()
