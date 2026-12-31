# 실패 알림 curl 이 거부(401)돼도 스텝이 성공인 것 재현 — 127.0.0.1 가짜 서버
import http.server, threading, subprocess, re
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(s):
        s.rfile.read(int(s.headers["Content-Length"])); b = b'{"ok":false,"error_code":401,"description":"Unauthorized"}'
        s.send_response(401); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)
    def log_message(s, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
y = open(__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/.github/workflows/collect-data.yml", encoding="utf-8").read()
cmd = y[y.index("          curl -s -X POST"):]
cmd = re.sub(r"\$\{\{.*?\}\}", "x", cmd).replace("https://api.telegram.org", f"http://127.0.0.1:{srv.server_port}")
r = subprocess.run(["bash", "-e", "-c", "TELEGRAM_BOT_TOKEN=t TELEGRAM_CHAT_ID=1\n" + cmd], capture_output=True); print("거부(401):", r.stdout.decode(), "→ 스텝 종료 코드", r.returncode)
srv.shutdown(); srv.server_close()
r = subprocess.run(["bash", "-e", "-c", "TELEGRAM_BOT_TOKEN=t TELEGRAM_CHAT_ID=1\n" + cmd], capture_output=True); print("접속 불가:", repr(r.stdout.decode() + r.stderr.decode()), "→ 스텝 종료 코드", r.returncode)
