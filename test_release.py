"""Offline integration tests: no connection to real Nexus or RF hardware."""
import hashlib,http.server,json,os,pathlib,sys,tempfile,threading,types,unittest,urllib.request,urllib.error

TMP=tempfile.TemporaryDirectory()
os.environ['PULSE_CONFIG_DIR']=TMP.name
path=pathlib.Path(TMP.name)
password='offline-test-only'
salt=b'\x11'*16
path.joinpath('settings.json').write_text(json.dumps({'radioid_lookup':False}))
path.joinpath('messenger.json').write_text(json.dumps({'enabled':True,'allowed':[1000001],'salt':salt.hex(),'hash':hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32).hex()}))
frames=[]
class FakeWS:
    def send(self,s):frames.append(json.loads(s))
    def close(self,timeout=1):pass
sys.modules['websocket']=types.SimpleNamespace(create_connection=lambda *a,**k:FakeWS())
import server
import pulse_messenger as messenger
SNAP={'ms':[{'issi':1000001,'groups':[262],'rssi_dbfs':-49.5,'registered_at':1700000000,'last_seen_secs_ago':5}], 'calls':[{'call_id':1,'call_type':'group','gssi':262,'caller_issi':1000001,'ts':2,'started_secs_ago':5}], 'brew_online':True, 'last_heard':[{'issi':1000001,'dest':262,'activity':'call_group','ts':'12:00:00'}], 'log':[{'ts':'12:00:00','level':'WARN','msg':'test warning'},{'ts':'12:00:01','level':'INFO','msg':'BrewEntity: sending SDS uuid=x src=1000001 dst=9999 type=3 84 bits'}]}
SITE={'config':{'available':True,'network':{'mcc':901,'mnc':9999},'cell':{'location_area':2,'colour_code':1,'derived_dl_hz':438300000,'derived_ul_hz':430700000,'duplex_spacing_hz':7600000},'rf_control':{'carrier_inhibited':False}},'timeslots':[{'ts':1,'state':'control'},{'ts':2,'state':'active'}]}
class MockNexus(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data={'/api/snapshot':SNAP,'/api/site':SITE,'/api/system':{'bs_uptime_secs':12,'cpu_temp_c':50.1}}.get(self.path,{})
        raw=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def log_message(self,*a):pass
class Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nx=http.server.ThreadingHTTPServer(('127.0.0.1',0),MockNexus)
        threading.Thread(target=cls.nx.serve_forever,daemon=True).start()
        server.UPSTREAM='http://127.0.0.1:'+str(cls.nx.server_port)
        messenger.URL=server.UPSTREAM+'/api/snapshot'
        cls.app=http.server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=cls.app.serve_forever,daemon=True).start()
        cls.url='http://127.0.0.1:'+str(cls.app.server_port)
    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown();cls.app.server_close();cls.nx.shutdown();cls.nx.server_close()
    def post(self,data,origin=None):
        headers={'Origin':origin or self.url,'Content-Type':'application/json','X-Pulse-SDS':'1'}
        req=urllib.request.Request(self.url+'/api/pulse-sds',data=json.dumps(data).encode(),headers=headers,method='POST')
        try:
            with urllib.request.urlopen(req) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:return e.code,json.load(e)
    def test_collection(self):
        d=server.collect_once();self.assertEqual(d['radios'][0]['issi'],1000001);self.assertEqual(d['cell']['duplex_spacing_hz'],7600000);self.assertEqual(d['network']['mcc'],901);self.assertTrue(d['sds'][0]['gps_candidate']);self.assertEqual(d['counts']['warnings'],1)
        self.assertEqual(server.collect_once()['counts']['warnings'],1)
        self.assertNotIn('log',d);server.DATA=d
        with urllib.request.urlopen(self.url+'/api/pulse') as r:self.assertTrue(json.load(r)['online'])
        with urllib.request.urlopen(self.url+'/') as r:self.assertIn(b'TETRA PULSE DASHBOARD',r.read())
    def test_messenger(self):
        self.assertEqual(self.post({'action':'history','password':'wrong'})[0],401)
        self.assertEqual(self.post({'action':'history','password':password},'http://invalid.test')[0],403)
        self.assertEqual(self.post({'action':'history','password':password})[0],200)
        def send(i,text):return self.post({'action':'send','password':password,'issi':i,'message':text})
        self.assertEqual(send(1000002,'denied')[0],400);messenger.SENDS.clear()
        self.assertEqual(send(1000001,'x'*141)[0],400);messenger.SENDS.clear()
        self.assertEqual(send(1000001,'Test')[0],200)
        self.assertEqual(frames,[{'type':'sds','dest_issi':1000001,'message':'Test'}])
        self.assertEqual(send(1000001,'rate limit')[0],429)
        self.assertEqual(self.post({'action':'history','password':password})[1]['history'][0]['message'],'Test')
if __name__=='__main__':unittest.main(verbosity=2)
