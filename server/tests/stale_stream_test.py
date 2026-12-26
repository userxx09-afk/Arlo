"""An expired Arlo stream address: live view and clips must ask Arlo for a new one.

pyaarlo hands out the last address for as long as it thinks the camera is streaming. Here its
"idle" message never came, so the camera (pyaarlo's own class, no network) offers an address
whose server hangs up. Needs pyaarlo and ffmpeg.
"""
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import os, socket, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from unittest.mock import MagicMock

D = tempfile.mkdtemp()
os.environ.update(DATA_DIR=D, CLIP_MAX_SECONDS="12", TRANSCODE_H264="true")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.makedirs(os.path.join(D, "clips"), exist_ok=True)

video = os.path.join(D, "cam.ts")
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=10:d=14",
                "-c:v", "libx264", "-g", "10", "-f", "mpegts", video], check=True)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        data = open(video, "rb").read()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
        try:
            if self.path == "/slow":        # at about the speed it plays, like a camera
                for i in range(140):
                    self.wfile.write(data[len(data) * i // 140:len(data) * (i + 1) // 140])
                    time.sleep(0.1)
            else:
                self.wfile.write(data)
        except OSError:
            pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
GOOD = f"http://127.0.0.1:{srv.server_address[1]}/video"

dead = socket.create_server(("127.0.0.1", 0))
def hang_up():
    while True:
        c, _ = dead.accept()
        c.recv(4096); c.close()
threading.Thread(target=hang_up, daemon=True).start()
EXPIRED = f"rtsp://127.0.0.1:{dead.getsockname()[1]}/expired"

from pyaarlo.camera import ArloCamera
from pyaarlo.storage import ArloStorage
from app import capture, garystv, liveview, store
store.init()
garystv.motion_started = lambda ev: None


def camera(cam_id, url):
    arlo = MagicMock()
    arlo.cfg.state_file = None
    arlo.cfg.library_days = 7
    arlo.st = ArloStorage(arlo)
    arlo.be.post.return_value = {"url": GOOD}
    cam = ArloCamera("Front Door", arlo, {"deviceId": cam_id, "deviceType": "camera",
                                          "parentId": "base", "userId": "u", "modelId": "TEST"})
    if url:
        cam._stream_url = url
        cam._local_users.add("streaming")
    return cam


class Rec:
    def __init__(self):
        self.st = {}
        self.capture = capture.LiveCapture(self)

    def cam_status(self, cam):
        return self.st.setdefault(cam.device_id, {})

    def motion_active(self, cam_id):
        return False

    def note_clip(self, *a, **k):
        pass


ok = True
def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""), flush=True)


def watch(rec, cam):
    """Watch live until it ends; (session, pictures seen)."""
    s = liveview.start(rec, cam)
    n = sum(1 for _ in s.frames())
    s.join(10)
    return s, n


rec = Rec()

cam = camera("live-ok", None)
s, n = watch(rec, cam)
check("live view, good address", n and cam._arlo.be.post.call_count == 1, f"{n} pictures")

cam = camera("live-stale", EXPIRED)
s, n = watch(rec, cam)
check("live view, expired address", n, f"{n} pictures, error={s.error}")
check("asked Arlo once", cam._arlo.be.post.call_count == 1, str(cam._arlo.be.post.call_count))

cam = camera("clip-stale", EXPIRED)
rec.capture.trigger(cam, "motion")
while rec.capture.busy("clip-stale"):
    time.sleep(0.2)
check("clip, expired address", store.query("clip-stale"), str(rec.st["clip-stale"].get("last_error")))

# Watching a clip as it records: when both are over, the camera's stream is stopped.
cam = camera("follow", None)
cam._arlo.be.post.return_value = {"url": GOOD.replace("/video", "/slow")}
rec.capture.trigger(cam, "motion")
while not rec.capture.recording_file("follow"):
    time.sleep(0.05)
s = liveview.start(rec, cam)
viewer = s.frames()
next(viewer)
while rec.capture.busy("follow"):
    time.sleep(0.2)
viewer.close()          # the viewer leaves after the clip is saved
s.join(20)
check("following a clip leaves no old address", s.following and cam._stream_url is None and not cam.has_any_local_users,
      f"following={s.following}, address={cam._stream_url}")

print("ALL OK" if ok else "SOME FAILED")
os._exit(0 if ok else 1)
