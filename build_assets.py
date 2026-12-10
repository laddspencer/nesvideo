#!/usr/bin/env python3
"""Build NES Video Player assets: build/chr.bin and build/idle.bin."""
import os

from nes_video_send import H, LEVELS, W, draw_text, pack, quantize

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "build")
os.makedirs(OUT, exist_ok=True)

# 256 tiles: tile b shows 4x4 quadrants with shades b&3, b>>2&3, b>>4&3, b>>6&3.
chr_data = bytearray(8192)
for b in range(256):
    q = (b & 3, (b >> 2) & 3, (b >> 4) & 3, (b >> 6) & 3)
    for y in range(8):
        lo = hi = 0
        for x in range(8):
            v = q[(y // 4) * 2 + (x // 4)]
            lo |= (v & 1) << (7 - x)
            hi |= ((v >> 1) & 1) << (7 - x)
        chr_data[b * 16 + y] = lo
        chr_data[b * 16 + 8 + y] = hi
with open(os.path.join(OUT, "chr.bin"), "wb") as f:
    f.write(chr_data)

# Idle screen shown until the first frame arrives.
img = [0] * (W * H)
draw_text(img, "NES VIDEO", 14, 6, 255)
draw_text(img, "PLAYER", 20, 13, 255)
for i in range(4):
    for y in range(24, 30):
        for x in range(8 + i * 12, 18 + i * 12):
            img[y * W + x] = LEVELS[i] if i else 40
draw_text(img, "WAITING FOR", 10, 35, 188)
draw_text(img, "FRAMES...", 14, 41, 188)
with open(os.path.join(OUT, "idle.bin"), "wb") as f:
    f.write(pack(quantize(img, dither=False)))
print("wrote chr.bin and idle.bin")
