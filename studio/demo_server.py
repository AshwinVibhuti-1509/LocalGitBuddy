"""Optional offline viewer for the public static website; no repository API."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import webbrowser

ROOT = Path(__file__).resolve().parents[1] / 'web'
ASSETS = {'/': ('index.html','text/html'), '/index.html': ('index.html','text/html'),
          '/style.css': ('style.css','text/css'), '/app.js': ('app.js','text/javascript'),
          '/evidence.js': ('evidence.js','text/javascript'), '/adapter.js': ('adapter.js','text/javascript'),
          '/demo-data.js': ('demo-data.js','text/javascript')}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        if self.headers.get_all('Host') != [f'127.0.0.1:{self.server.server_port}'] or self.path not in ASSETS:
            self.send_error(404,'Not found'); return
        file, kind = ASSETS[self.path]
        raw = (ROOT / file).read_bytes()
        self.send_response(200)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers(); self.wfile.write(raw)
    def do_POST(self): self.send_error(405,'Static demo only')

def main():
    parser=argparse.ArgumentParser(description='Offline synthetic Studio Web preview')
    parser.add_argument('--no-browser',action='store_true'); parser.add_argument('--port',type=int,default=0)
    args=parser.parse_args()
    with ThreadingHTTPServer(('127.0.0.1',args.port),Handler) as server:
        url=f'http://127.0.0.1:{server.server_port}/'
        print('Synthetic-only demonstration:',url,flush=True)
        if not args.no_browser: webbrowser.open(url)
        try: server.serve_forever()
        except KeyboardInterrupt: pass

if __name__=='__main__': main()
