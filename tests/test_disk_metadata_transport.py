"""Absolute network bounds are real process limits, not socket inactivity claims."""
import ctypes
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import developaid_disk_metadata_transport as transport

URL='https://cloud-api.yandex.net/v1/disk/public/resources?'+urllib.parse.urlencode(
    dict(public_key='https://disk.yandex.ru/d/transport-fixture',path='/',limit=100,offset=0))


@pytest.fixture
def child(monkeypatch,tmp_path):
    """Use production spawn ENV/FD guards, replacing only the stdlib test opener."""
    script=tmp_path/'local_worker.py'
    script.write_text('''import importlib.util,io,json,os,socket,sys,time,urllib.request
spec=importlib.util.spec_from_file_location('metadata_transport',sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
mode,port=sys.argv[3:5]
if mode.startswith('wire-'):
 sys.stdin.buffer.readline(8193)
 replies={'wire-malformed':b'broken\\n','wire-duplicate':b'{"id":1,"id":1,"ok":true,"value":{}}\\n','wire-sequence':b'{"id":2,"ok":true,"value":{}}\\n','wire-nan':b'{"id":1,"ok":true,"value":{"x":NaN}}\\n','wire-array':b'{"id":1,"ok":true,"value":[]}\\n','wire-pipeline':b'{"id":1,"ok":true,"value":{}}\\n{}\\n'}
 sys.stdout.buffer.write(b'x'*(m.MAX_JSON+1) if mode=='wire-oversize' else replies[mode]);sys.stdout.buffer.flush();time.sleep(10);sys.exit(0)
class Response(io.BytesIO):
 def __init__(self):
  raw=json.dumps({'type':'dir','_embedded':{'items':[],'total':0},'environment':dict(os.environ),'modules':list(sys.modules),'fds':[os.readlink('/proc/self/fd/'+f) for f in os.listdir('/proc/self/fd') if f not in ('0','1','2') and os.path.exists('/proc/self/fd/'+f)]}).encode();super().__init__(raw);self.headers={'Content-Length':str(len(raw))}
class Opener:
 def open(self,request,timeout):
  assert request.full_url.startswith('https://cloud-api.yandex.net/v1/disk/public/resources?')
  if mode=='fast':return Response()
  if mode=='dns':socket.getaddrinfo=lambda *a,**k:time.sleep(10)
  return urllib.request.urlopen('http://127.0.0.1:'+port+'/'+mode,timeout=timeout)
m._worker(int(sys.argv[2]),opener=Opener())
''')
    original=subprocess.Popen;processes=[];mode=['fast','0'];kwargs_seen=[]
    def spawn(args,**kwargs):
        assert args[1:4]==['-I','-S','-B']and args[-2]=='--worker'
        kwargs_seen.append(kwargs)
        process=original([sys.executable,'-I','-S','-B',str(script),str(Path(transport.__file__).resolve()),
                          str(os.getpid()),*mode],**kwargs)
        processes.append(process);return process
    monkeypatch.setattr(transport.subprocess,'Popen',spawn)
    yield mode,processes,kwargs_seen
    for process in processes:
        if process.poll()is None:process.kill()
        process.wait(timeout=2)


def test_clean_stdlib_child_reuses_one_process_and_never_inherits_keys_or_locks(child,monkeypatch,tmp_path):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY','synthetic-parent-admin-secret')
    monkeypatch.setenv('SYNTHETIC_PROVIDER_KEY','synthetic-provider-secret')
    lock=(tmp_path/'private-lock').open('wb');os.set_inheritable(lock.fileno(),True);fcntl.flock(lock,fcntl.LOCK_EX)
    calls=[]
    try:
        with transport.MetadataRPC(lambda:calls.append('gate'))as rpc:
            one=json.loads(rpc.read(URL,transport.MAX_JSON));two=json.loads(rpc.read(URL,transport.MAX_JSON))
        assert len(child[1])==1 and child[1][0].poll()is not None and len(calls)>=6
        for value in (one,two):
            assert set(value['environment'])<={'PATH','LANG','LC_CTYPE'}
            assert not any(name.startswith('developaid')or name=='main'for name in value['modules'])
            assert not any(str(tmp_path/'private-lock')in path for path in value['fds'])
        assert child[2][0]['env']=={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        assert child[2][0]['close_fds']and child[2][0]['start_new_session']
    finally:lock.close()


@pytest.fixture
def drip_server():
    payload=b'{"type":"dir","_embedded":{"items":[],"total":0}}'
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            try:
                if self.path=='/headers':
                    for byte in b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n':
                        self.wfile.write(bytes([byte]));self.wfile.flush();time.sleep(.04)
                else:
                    self.send_response(200);self.send_header('Content-Length',str(len(payload)));self.end_headers()
                    for byte in payload:
                        self.wfile.write(bytes([byte]));self.wfile.flush();time.sleep(.04)
            except (BrokenPipeError,ConnectionResetError):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01});thread.start()
    yield server.server_port
    server.shutdown();server.server_close();thread.join(2)


@pytest.mark.parametrize('mode',['body','headers','dns'])
def test_real_urllib_body_headers_and_blocked_dns_have_parent_absolute_bound(child,drip_server,mode):
    child[0][:]=[mode,str(drip_server)]
    started=time.monotonic()
    with transport.MetadataRPC(lambda:None,seconds=1,request_seconds=.2)as rpc:
        with pytest.raises(transport.MetadataProblem):rpc.read(URL,1024)
    assert time.monotonic()-started<1.5
    assert len(child[1])==1 and child[1][0].poll()is not None


@pytest.mark.parametrize('reason',['stop','off','manual','rotation'])
def test_parent_cancellation_interrupts_dns_and_reaps_without_waiting_for_socket(child,drip_server,reason):
    child[0][:]=['dns',str(drip_server)]
    started=time.monotonic()
    class Cancelled(Exception):pass
    def current():
        if time.monotonic()-started>.15:raise Cancelled(reason)
    with transport.MetadataRPC(current,seconds=10,request_seconds=10)as rpc:
        with pytest.raises(Cancelled):rpc.read(URL,1024)
    assert time.monotonic()-started<1.5 and child[1][0].poll()is not None


@pytest.mark.parametrize('url,download',[
    ('https://cloud-api.yandex.net/v1/disk/public/resources/download?x=1',False),
    ('https://evil.test/v1/disk/public/resources?x=1',False),
    (URL.replace('https:','http:'),False),(URL+'&offset=0',False),(URL,True),
])
def test_only_exact_metadata_url_and_caps_are_admitted_before_process_start(child,url,download):
    with transport.MetadataRPC(lambda:None)as rpc:
        with pytest.raises(transport.MetadataProblem):rpc.read(url,1024,download=download)
    assert child[1]==[]


def test_overall_budget_prevents_another_request_even_when_individual_requests_succeed(child):
    with transport.MetadataRPC(lambda:None,seconds=.3,request_seconds=1)as rpc:
        assert json.loads(rpc.read(URL,transport.MAX_JSON))['type']=='dir'
        time.sleep(.31)
        with pytest.raises(transport.MetadataProblem):rpc.read(URL,1024)
    assert len(child[1])==1 and child[1][0].poll()is not None


def test_kernel_parent_death_protection_kills_and_reaps_idle_worker(tmp_path):
    # Become the temporary Linux subreaper so the test itself can reap the
    # deliberately orphaned grandchild rather than leave a zombie for PID1.
    libc=ctypes.CDLL(None,use_errno=True);old=ctypes.c_int()
    assert libc.prctl(37,ctypes.byref(old),0,0,0)==0
    assert libc.prctl(36,1,0,0,0)==0
    script=tmp_path/'parent_death_probe.py'
    script.write_text('''import importlib.util,io,json,os,subprocess,sys
spec=importlib.util.spec_from_file_location('transport',sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Response(io.BytesIO):
 def __init__(self):super().__init__(b'{"type":"dir"}');self.headers={}
class Opener:
 def open(self,*a,**k):return Response()
if sys.argv[2]=='worker':m._worker(int(sys.argv[3]),opener=Opener());sys.exit(0)
rpc=m.MetadataRPC(lambda:None)
rpc._spawn=lambda:subprocess.Popen([sys.executable,'-I','-S','-B',__file__,sys.argv[1],'worker',str(os.getpid())],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},close_fds=True,start_new_session=True)
rpc.read(sys.argv[3],1024)
print(rpc.process.pid,flush=True)
os._exit(0)
''')
    helper=None;worker_pid=None;reaped=False
    try:
        helper=subprocess.Popen([sys.executable,'-I','-S','-B',str(script),str(Path(transport.__file__).resolve()),'parent',URL],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},close_fds=True)
        output,error=helper.communicate(timeout=3)
        assert helper.returncode==0,error.decode()
        worker_pid=int(output)
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            pid,status=os.waitpid(worker_pid,os.WNOHANG)
            if pid:
                reaped=True
                assert os.WIFSIGNALED(status)and os.WTERMSIG(status)==signal.SIGKILL
                break
            time.sleep(.01)
        assert reaped,'parent-death protection left a live network worker'
    finally:
        if helper is not None and helper.poll()is None:helper.kill();helper.wait(timeout=2)
        if worker_pid is not None and not reaped:
            os.kill(worker_pid,signal.SIGKILL);os.waitpid(worker_pid,0)
        assert libc.prctl(36,old.value,0,0,0)==0


def test_default_weekly_path_uses_bounded_rpc_but_native_catalog_stays_in_parent(child,monkeypatch,tmp_path):
    import developaid_contract_disk_weekly as weekly
    import developaid_contract_disk_source as disk
    import developaid_monitor as monitor
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor');monitor._project_dir('Fixture')
    for name in ('scan','stage','apply','rows','native_hashes'):
        monkeypatch.setattr(disk,name,lambda *a,**k:pytest.fail('native intake invoked'))
    epoch=lambda binding:weekly.authorization_epoch('synthetic-parent-only',binding)
    source='https://disk.yandex.ru/d/transport-fixture'
    weekly.configure('Fixture',source,True,'',epoch=epoch,now=1800000000)
    assert weekly.run_due(epoch=epoch,now=1800000000+weekly.INTERVAL)=={'checked':1}
    value=weekly.view('Fixture',epoch=epoch)
    assert value['baseline']=='first'and value['last_success_at']and value['files']==[]
    assert len(child[1])==1 and child[1][0].poll()is not None
    root=monitor._project_dir('Fixture')/'.contract_disk_sources'
    assert not any((root/name).exists()for name in ('latest.json','catalogs','stages','bytes'))


@pytest.mark.parametrize('mode',['malformed','duplicate','sequence','nan','array','pipeline','oversize'])
def test_rpc_is_strict_bounded_unambiguous_json_and_reaps_bad_child(child,mode):
    child[0][:]=['wire-'+mode,'0']
    with transport.MetadataRPC(lambda:None,request_seconds=1)as rpc:
        with pytest.raises(transport.MetadataProblem):rpc.read(URL,1024)
    assert len(child[1])==1 and child[1][0].poll()is not None


@pytest.mark.parametrize('limit',[True,0,transport.MAX_JSON+1])
def test_rpc_limit_is_strict_and_cannot_exceed_metadata_cap_before_spawn(child,limit):
    with transport.MetadataRPC(lambda:None)as rpc:
        with pytest.raises(transport.MetadataProblem):rpc.read(URL,limit)
    assert not child[1]


def test_parent_source_guard_exception_is_preserved_instead_of_provider_error(child,drip_server):
    child[0][:]=['dns',str(drip_server)];started=time.monotonic()
    class PrivateSourceProblem(ValueError):pass
    def current():
        if time.monotonic()-started>.15:raise PrivateSourceProblem()
    with transport.MetadataRPC(current,request_seconds=1)as rpc:
        with pytest.raises(PrivateSourceProblem):rpc.read(URL,1024)
    assert child[1][0].poll()is not None
