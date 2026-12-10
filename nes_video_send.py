#!/usr/bin/env python3
"""Stream video into the NES Video Player ROM through RetroArch.

RetroArch must be running "NES Video Player.nes" with network commands
enabled (network_cmd_enable = true, UDP port 55355). Frames are written
straight into the NES's RAM with WRITE_CORE_MEMORY.

Examples:
  nes_video_send.py --host 192.168.1.100 --demo
  nes_video_send.py --host 192.168.1.100 movie.mp4 --loop
  nes_video_send.py --host 192.168.1.100 --selftest
  nes_video_send.py movie.mp4      (run on the handheld itself: host 127.0.0.1)

Video files are decoded with ffmpeg (must be on PATH). The picture is
64x48 pixels in 4 shades of grey, 30 frames per second at most.
"""
import argparse
import math
import shutil
import socket
import subprocess
import sys
import time

W, H = 64, 48
FRAME_BYTES = 768
SEQ, ACK, MAGIC = 0xF0, 0xF1, 0xF8
BUFFERS = (0x0200, 0x0500)
# Approximate brightness of the four NES greys used ($0F, $00, $10, $30).
LEVELS = (0, 116, 188, 255)


# ---------------------------------------------------------------- picture

def quantize(gray, dither=True):
    """64x48 grey values (0-255) -> 64x48 shade indices (0-3)."""
    px = [float(v) for v in gray]
    out = [0] * (W * H)
    for y in range(H):
        for x in range(W):
            i = y * W + x
            v = px[i]
            best = min(range(4), key=lambda k: abs(LEVELS[k] - v))
            out[i] = best
            if not dither:
                continue
            err = v - LEVELS[best]
            if x + 1 < W:
                px[i + 1] += err * 7 / 16
            if y + 1 < H:
                if x > 0:
                    px[i + W - 1] += err * 3 / 16
                px[i + W] += err * 5 / 16
                if x + 1 < W:
                    px[i + W + 1] += err * 1 / 16
    return out


def pack(shades):
    """64x48 shade indices -> 768 tile bytes (2x2 pixels per tile)."""
    out = bytearray(FRAME_BYTES)
    for ty in range(24):
        for tx in range(32):
            i = (ty * 2) * W + tx * 2
            out[ty * 32 + tx] = (shades[i] | shades[i + 1] << 2 |
                                 shades[i + W] << 4 | shades[i + W + 1] << 6)
    return bytes(out)


BAYER4 = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


def make_converter(mode):
    """Return a function: 64x48 grey values (0-255) -> 768 frame bytes.

    "ordered": 4x4 Bayer dithering. Stable from frame to frame (no
               shimmer) and fast: everything is a table lookup.
    "none":    nearest grey, also table driven.
    "fs":      Floyd-Steinberg error diffusion; nicest for stills but
               several times slower and it shimmers in motion.
    """
    if mode == "fs":
        return lambda gray: pack(quantize(gray, True))

    def shade(v, t):
        for k in range(3):
            if v <= LEVELS[k + 1]:
                frac = (v - LEVELS[k]) / float(LEVELS[k + 1] - LEVELS[k])
                return k + 1 if frac > t else k
        return 3

    tables = {}
    plan = []
    for ty in range(24):
        for tx in range(32):
            entry = []
            for n, (dx, dy) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
                x, y = tx * 2 + dx, ty * 2 + dy
                t = (BAYER4[y & 3][x & 3] + 0.5) / 16 if mode == "ordered" else 0.5
                key = (t, n * 2)
                if key not in tables:
                    tables[key] = [shade(v, t) << (n * 2) for v in range(256)]
                entry += [y * W + x, tables[key]]
            plan.append(tuple(entry))

    def convert(gray):
        return bytes(t0[gray[a]] | t1[gray[b]] | t2[gray[c]] | t3[gray[d]]
                     for a, t0, b, t1, c, t2, d, t3 in plan)
    return convert


# ---------------------------------------------------------------- sources

FONT3x5 = {
    "A": "### #.# ### #.# #.#", "B": "##. #.# ##. #.# ##.", "C": "### #.. #.. #.. ###",
    "D": "##. #.# #.# #.# ##.", "E": "### #.. ##. #.. ###", "F": "### #.. ##. #.. #..",
    "G": "### #.. #.# #.# ###", "H": "#.# #.# ### #.# #.#", "I": "### .#. .#. .#. ###",
    "K": "#.# #.# ##. #.# #.#", "L": "#.. #.. #.. #.. ###", "M": "#.# ### ### #.# #.#",
    "N": "##. #.# #.# #.# #.#", "O": "### #.# #.# #.# ###", "P": "### #.# ### #.. #..",
    "R": "##. #.# ##. #.# #.#", "S": "### #.. ### ..# ###", "T": "### .#. .#. .#. .#.",
    "U": "#.# #.# #.# #.# ###", "V": "#.# #.# #.# #.# .#.", "W": "#.# #.# ### ### #.#",
    "Y": "#.# #.# .#. .#. .#.", "0": "### #.# #.# #.# ###", "1": ".#. ##. .#. .#. ###",
    "2": "### ..# ### #.. ###", "3": "### ..# ### ..# ###", "4": "#.# #.# ### ..# ..#",
    "5": "### #.. ### ..# ###", "6": "### #.. ### #.# ###", "7": "### ..# ..# ..# ..#",
    "8": "### #.# ### #.# ###", "9": "### #.# ### ..# ###", ".": "... ... ... ... .#.",
    "!": ".#. .#. .#. ... .#.", ":": "... .#. ... .#. ...", "-": "... ... ### ... ...",
    " ": "... ... ... ... ...",
}


def draw_text(img, text, x0, y0, value):
    """Draw 3x5 text into a 64x48 list of grey values."""
    for n, ch in enumerate(text.upper()):
        rows = FONT3x5.get(ch, FONT3x5[" "]).split()
        for gy, row in enumerate(rows):
            for gx, c in enumerate(row):
                x, y = x0 + n * 4 + gx, y0 + gy
                if c == "#" and 0 <= x < W and 0 <= y < H:
                    img[y * W + x] = value


def demo_frames(seconds=None, fps=30):
    """A built-in test animation: plasma, a bouncing ball and a counter."""
    n = 0
    while seconds is None or n < seconds * fps:
        t = n / fps
        img = [0] * (W * H)
        for y in range(H):
            for x in range(W):
                v = (math.sin(x / 6.0 + t) + math.sin(y / 5.0 - t * 1.3) +
                     math.sin((x + y) / 9.0 + t * 0.7))
                img[y * W + x] = max(0, min(255, int(60 + 40 * v)))
        bx = 32 + 24 * math.sin(t * 1.7)
        by = 24 + 16 * abs(math.sin(t * 2.9)) * -1 + 8
        for y in range(H):
            for x in range(W):
                if (x - bx) ** 2 + (y - by) ** 2 < 36:
                    img[y * W + x] = 255
        draw_text(img, "NES VIDEO", 2, 2, 255)
        draw_text(img, "%04d" % n, 46, 41, 255)
        yield img
        n += 1


def video_frames(path, fps):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("ffmpeg is needed to play video files (e.g. `brew install ffmpeg`).")
    vf = ("fps=%g,scale=%d:%d:force_original_aspect_ratio=decrease:flags=area,"
          "pad=%d:%d:(ow-iw)/2:(oh-ih)/2" % (fps, W, H, W, H))
    proc = subprocess.Popen([ffmpeg, "-loglevel", "error", "-i", path, "-vf", vf,
                             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                            stdout=subprocess.PIPE)
    try:
        while True:
            data = proc.stdout.read(W * H)
            if len(data) < W * H:
                break
            yield list(data)
    finally:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------- RetroArch link

class RetroArch:
    def __init__(self, host, port, chunk):
        self.addr = (host, port)
        self.chunk = chunk
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(1.0)

    def send(self, text):
        self.sock.sendto(text.encode("ascii"), self.addr)

    def drain(self):
        self.sock.setblocking(False)
        try:
            while True:
                self.sock.recv(65536)
        except (BlockingIOError, OSError):
            pass
        finally:
            self.sock.settimeout(1.0)

    def write(self, address, data):
        for off in range(0, len(data), self.chunk):
            part = data[off:off + self.chunk]
            self.send("WRITE_CORE_MEMORY %X %s" % (address + off,
                                                   " ".join("%02X" % b for b in part)))

    def read(self, address, n, timeout=1.0):
        self.drain()
        self.send("READ_CORE_MEMORY %X %d" % (address, n))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                reply = self.sock.recv(65536).decode("ascii", "replace").split()
            except socket.timeout:
                break
            if reply[:1] != ["READ_CORE_MEMORY"]:
                continue
            if len(reply) >= 3 and reply[2] == "-1":
                raise RuntimeError("RetroArch: " + " ".join(reply[3:]))
            return bytes(int(b, 16) for b in reply[2:2 + n])
        raise TimeoutError("no reply from RetroArch at %s:%d" % self.addr)


def connect(args):
    ra = RetroArch(args.host, args.port, args.chunk)
    try:
        sig = ra.read(MAGIC, 4)
    except TimeoutError:
        sys.exit("No reply from RetroArch at %s:%d. Is the NES Video Player ROM running "
                 "with network commands enabled?" % (args.host, args.port))
    except RuntimeError as e:
        sys.exit(str(e))
    if sig != b"NVP1":
        sys.exit("RetroArch answered, but the NES Video Player ROM is not running "
                 "(signature %r)." % sig)
    return ra


def selftest(ra):
    pattern = bytes((i * 37 + 11) & 0xFF for i in range(FRAME_BYTES))
    ra.write(BUFFERS[1], pattern)
    time.sleep(0.2)
    back = b"".join(ra.read(BUFFERS[1] + off, 128) for off in range(0, FRAME_BYTES, 128))
    ok = back == pattern
    print("write/read-back of %d bytes in %d-byte chunks: %s"
          % (FRAME_BYTES, ra.chunk, "OK" if ok else "MISMATCH"))
    return ok


def stream(ra, frames, fps, convert, quiet):
    ack = ra.read(ACK, 1)[0]
    seq = (ack + 1) & 0xFF  # resume after whatever is on screen
    interval = 1.0 / fps
    start = next_t = time.time()
    sent = waits = lost = 0
    for img in frames:
        data = convert(img)
        # Never overwrite the buffer the NES is still copying (frame seq-2).
        # (UDP can drop a reply on Wi-Fi; a missed check is skipped, not fatal.)
        if sent % 8 == 0 or waits:
            for _ in range(100):
                try:
                    ack = ra.read(ACK, 1, timeout=0.25)[0]
                except TimeoutError:
                    lost += 1
                    break
                if (seq - ack) & 0xFF in (1, 2):
                    break
                waits += 1
                time.sleep(0.005)
        ra.write(BUFFERS[seq & 1], data)
        ra.send("WRITE_CORE_MEMORY %X %02X" % (SEQ, seq))
        seq = (seq + 1) & 0xFF
        sent += 1
        next_t += interval
        delay = next_t - time.time()
        if delay > 0:
            time.sleep(delay)
        elif delay < -0.5:
            next_t = time.time()  # fell far behind: resync rather than rush
        if not quiet and sent % fps == 0:
            print("\r%d frames, %.1f fps, NES waits %d, lost replies %d"
                  % (sent, sent / (time.time() - start), waits, lost), end="", flush=True)
        ra.drain()
    if not quiet:
        print()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("video", nargs="?", help="video file (needs ffmpeg)")
    ap.add_argument("--host", default="127.0.0.1", help="device running RetroArch")
    ap.add_argument("--port", type=int, default=55355)
    ap.add_argument("--fps", type=float, default=30.0, help="at most 30")
    ap.add_argument("--demo", action="store_true", help="play the built-in test animation")
    ap.add_argument("--seconds", type=float, help="stop the demo after this long")
    ap.add_argument("--loop", action="store_true", help="repeat the video")
    ap.add_argument("--dither", choices=("ordered", "fs", "none"), default="ordered",
                    help="ordered (default, fast, steady), fs (error diffusion), none")
    ap.add_argument("--chunk", type=int, default=256, help="bytes per network write")
    ap.add_argument("--selftest", action="store_true", help="check RAM writes and exit")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    fps = min(args.fps, 30.0)

    convert = make_converter(args.dither)
    ra = connect(args)
    if args.selftest:
        sys.exit(0 if selftest(ra) else 1)
    if not args.demo and not args.video:
        ap.error("give a video file or --demo")
    try:
        while True:
            frames = demo_frames(args.seconds, fps) if args.demo else video_frames(args.video, fps)
            stream(ra, frames, fps, convert, args.quiet)
            if not args.loop:
                break
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
