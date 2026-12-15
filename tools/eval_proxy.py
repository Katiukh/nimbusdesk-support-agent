"""Loopback-only test relay: first successful write can lose its response."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import httpx

@contextmanager
def relay(target):
    state = {'mode': None, 'injected': False, 'upstream_status': None}
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def forward(self):
            length=int(self.headers.get('Content-Length',0))
            body=self.rfile.read(length) if length else b''
            headers={k:v for k,v in self.headers.items() if k.lower() in {'authorization','idempotency-key','x-tools-write-token','content-type'}}
            with lock:
                fail=not state['injected'] and ((self.command=='GET' and state['mode']=='http_error_once') or (self.command=='POST' and state['mode']=='llm_error_once'))
                if fail: state['injected']=True
            if fail:
                self.reply(503,b'{"detail":"Injected failure"}'); return
            try:
                with httpx.Client(timeout=30,trust_env=False) as client:
                    r=client.request(self.command,target+self.path,headers=headers,content=body)
            except httpx.RequestError:
                self.reply(502,b'{"detail":"Upstream unavailable"}'); return
            with lock:
                lose=self.command=='POST' and self.path.split('?')[0]=='/tickets' and r.is_success and state['mode']=='lost_write_response_once' and not state['injected']
                if lose: state.update(injected=True,upstream_status=r.status_code)
            if lose:
                self.close_connection=True
                try: self.connection.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                return
            self.reply(r.status_code,r.content,r.headers.get('content-type','application/json'))
        def reply(self,status,body,ctype='application/json'):
            self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        do_GET=forward
        do_POST=forward
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try: yield f'http://127.0.0.1:{server.server_port}',state
    finally: server.shutdown(); server.server_close(); thread.join()
