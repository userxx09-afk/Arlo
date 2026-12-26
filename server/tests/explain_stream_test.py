"""A stream that won't open: the log says what the stream server answered, without secrets.
Needs ffmpeg."""
import logging, os, socket, sys, tempfile, threading, time, types

os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from app import capture, liveview

TOKEN = "s3cretTokenValue_0123456789abcdef"
lines = []
h = logging.Handler(); h.emit = lambda r: lines.append(r.getMessage())
capture.log.addHandler(h); capture.log.propagate = False


def server(reply):
    s = socket.create_server(("127.0.0.1", 0))

    def run():
        while True:
            c, _ = s.accept()
            while True:
                d = c.recv(4096).decode(errors="replace")
                if not d:
                    break
                r = reply(d.split()[0], next(l for l in d.split("\r\n") if l.lower().startswith("cseq")))
                if not r:
                    break
                c.sendall(r.encode())
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return f"rtsp://127.0.0.1:{s.getsockname()[1]}/vzmodulelive/CAM?egressToken={TOKEN}"


def cam(i):
    return types.SimpleNamespace(name=f"Cam{i}", device_id=f"id{i}", state="unavailable", battery_level=77,
                                 _attrs={"modelId": "VMC2052A", "interfaceVersion": "i010", "userRole": "USER",
                                         "userId": "ME-PRIVATE", "owner": {"ownerId": "OTHER-PRIVATE"}})


SDP = f"v=0\r\no=- 1 1 IN IP4 10.1.2.3\r\ns=x\r\na=control:rtsp://h/{TOKEN}\r\n"
OPT = "RTSP/1.0 200 OK\r\n{c}\r\nPublic: DESCRIBE\r\n\r\n"
cases = {
    "hangs up": (lambda m, c: None, "End of file"),
    "no media": (lambda m, c: OPT.format(c=c) if m == "OPTIONS" else
                 f"RTSP/1.0 200 OK\r\n{c}\r\nSession: {TOKEN}\r\nContent-Base: rtsp://h/{TOKEN}/\r\n"
                 f"Content-Type: application/sdp\r\nContent-Length: {len(SDP)}\r\n\r\n{SDP}", "RTSP/1.0 200 OK"),
    "refused": (lambda m, c: OPT.format(c=c) if m == "OPTIONS" else
                f"RTSP/1.0 454 Session Not Found\r\n{c}\r\n\r\n", "454"),
}
ok = True
for i, (name, (reply, want)) in enumerate(cases.items()):
    lines.clear()
    capture.explain_stream(cam(i), server(reply))
    text = "\n".join(lines)
    good = want in text and "shared=True" in text and not any(
        x in text for x in (TOKEN, "PRIVATE", "10.1.2.3", "vzmodulelive", "127.0.0.1"))
    ok &= good
    print("PASS" if good else "FAIL", name)
    print("  " + text.replace("\n", "\n  "))
n = len(lines)
capture.explain_stream(cam(i), "rtsp://127.0.0.1:1/x")
ok &= len(lines) == n
print("PASS" if len(lines) == n else "FAIL", "not again for the same camera right away")

# A real live view on a server that takes the connection and never answers: every try lasts until
# ffmpeg's 10 s timeout, and the log must still get its explanation.
capture._EXPLAIN_WAIT = 14
lines.clear()
url = server(lambda m, c: time.sleep(60))
c = cam("Silent")
c.stop_stream = lambda: None
rec = types.SimpleNamespace(capture=types.SimpleNamespace(
    recording_file=lambda i: None, open_stream=lambda c: url, busy=lambda i: False))
s = liveview.start(rec, c)
list(s.frames())
text = "\n".join(lines)
good = s.error and "stream won't open" in text and "> OPTIONS" in text and "no video after" in text and TOKEN not in text
ok &= bool(good)
print("PASS" if good else "FAIL", "live view on a silent server")
print("  " + text.replace("\n", "\n  "))
print("ALL OK" if ok else "SOME FAILED")
os._exit(0 if ok else 1)
