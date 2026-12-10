#!/usr/bin/env python3
"""Local test of the NES Video Player ROM in nes-py (no RetroArch needed).

Injects frames straight into emulated RAM using the same protocol as
nes_video_send.py, checks every pixel on screen and measures frame rate.
Usage: test_local.py ROM OUTDIR
"""
import os
import struct
import sys
import zlib

from nes_py import NESEnv

from nes_video_send import (ACK, BUFFERS, FRAME_BYTES, H, SEQ, W, demo_frames,
                            pack, quantize)


def save_png(path, frame):
    h, w, _ = frame.shape
    raw = b"".join(b"\x00" + frame[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(raw, 9)))
        f.write(chunk(b"IEND", b""))


def screen_shades(obs):
    """Read back the 64x48 picture (scanlines 16-207) as shade indices."""
    # map the 4 rendered colours (by brightness order) to 0..3
    samples = {}
    shades = []
    for y in range(H):
        for x in range(W):
            r, g, b = obs[16 + y * 4 + 2, x * 4 + 2]
            shades.append(int(r) + int(g) + int(b))
            samples[shades[-1]] = True
    levels = sorted(samples)
    return [levels.index(v) for v in shades], levels


def main():
    rom, outdir = sys.argv[1:3]
    os.makedirs(outdir, exist_ok=True)
    env = NESEnv(rom)
    env.reset()
    ram = env.ram
    obs = [None]

    def step(n=1):
        for _ in range(n):
            obs[0], _, _, _ = env.step(0)

    step(30)
    save_png(os.path.join(outdir, "1_idle.png"), obs[0])
    assert bytes(ram[0xF8:0xFC]) == b"NVP1", "signature missing"
    # The bottom border must be black and the sprite-0 split must not show.
    assert obs[0][210:240].max() == 0, "border below the picture should be black"

    def inject(seq, data):
        base = BUFFERS[seq & 1]
        ram[base:base + FRAME_BYTES] = list(data)
        ram[SEQ] = seq

    # 1. exact pixel check with a pattern using all four shades
    pattern = [((x // 4) + (y // 3)) % 4 for y in range(H) for x in range(W)]
    inject(1, pack(pattern))
    step(4)
    got, levels = screen_shades(obs[0])
    save_png(os.path.join(outdir, "2_pattern.png"), obs[0])
    assert ram[ACK] == 1, "ACK should follow SEQ"
    assert len(levels) == 4 and got == pattern, "picture does not match what was injected"
    print("pixel-exact pattern: OK (4 shades on screen)")

    # 2. throughput: a new frame every 2 NES frames, as fast as the ROM allows
    seq, shown, skipped, nes_frames = 2, 0, 0, 0
    frames = demo_frames(seconds=4)
    for img in frames:
        inject(seq & 0xFF, pack(quantize(img)))
        last_ack = ram[ACK]
        step(2)
        nes_frames += 2
        if ram[ACK] != last_ack:
            shown += 1
        if (seq - ram[ACK]) & 0xFF > 2:
            skipped += 1
        if seq == 40:
            save_png(os.path.join(outdir, "3_demo.png"), obs[0])
        seq += 1
    print("demo: injected %d frames over %d NES frames, %d shown (%.1f fps), "
          "%d times the ROM fell more than a frame behind"
          % (seq - 2, nes_frames, shown, shown * 60.0 / nes_frames, skipped))
    assert shown >= (seq - 2) * 0.95, "ROM should keep up with 30 fps"

    # 3. the final picture matches the last frame injected
    step(4)
    got, _ = screen_shades(obs[0])
    want = quantize(img)
    same = sum(a == b for a, b in zip(got, want))
    print("last frame on screen matches: %d/%d pixels" % (same, W * H))
    assert same == W * H
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
