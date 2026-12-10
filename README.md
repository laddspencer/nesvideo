# nesvideo

A video player for the NES, where the video doesn't come from the cartridge:
something outside the console writes each frame straight into the NES's RAM,
and a tiny ROM puts it on screen.

In practice that "something" is RetroArch's network command interface. A
Python script decodes a video with ffmpeg, shrinks it to 64×48 pixels in four
shades of grey, and writes every frame into the running emulator's memory at
up to 30 frames per second.

```
 video file ──ffmpeg──▶ nes_video_send.py ──UDP: WRITE_CORE_MEMORY──▶ RetroArch (FCEUmm)
                          64×48, 4 greys,                              └─ NES RAM ─▶ NES Video Player.nes
                          768 bytes/frame                                              └─▶ screen
```

It has been tested on an Anbernic RG35XX Plus running KNULLI (Batocera-based),
with RetroArch 1.22 and the FCEUmm core, both with the sender running on the
handheld itself and from a Mac over Wi-Fi.

## Features

- 64×48 pixels, 4 shades of grey (black, dark grey, light grey, white)
- 30 frames per second, with no tearing (frames are double-buffered)
- Plain NROM cartridge (mapper 0): 16 KB of code, 8 KB of graphics
- Ordered (Bayer) dithering by default, which stays stable from frame to frame
- A sender written in plain Python (3.7 or newer, standard library only);
  ffmpeg is only needed for video files
- A built-in demo animation and a self-test that needs no video at all

There is **no sound** yet.

## Files

| File | What it is |
|---|---|
| `nesvideo.s` | The NES ROM (6502 assembly for ca65) |
| `nrom.cfg` | Linker configuration for ld65 |
| `build_assets.py` | Generates the tile graphics and the "waiting for frames" screen |
| `nes_video_send.py` | Converts video and streams it into the emulator |
| `play.sh` | Runs on the handheld: launches the ROM if needed, then plays a video |
| `test_local.py` | Tests the ROM in the nes-py emulator, pixel for pixel |

## Building

You need [cc65](https://cc65.github.io/) (for `ca65` and `ld65`) and Python 3.

```sh
python3 build_assets.py
ca65 nesvideo.s -o build/nesvideo.o
ld65 -C nrom.cfg build/nesvideo.o -o "build/NES Video Player.nes"
```

The ROM ends up in `build/NES Video Player.nes`.

## Setting up the emulator

RetroArch only accepts memory writes over the network when network commands
are switched on. On Batocera or KNULLI you can switch them on for this one ROM
by adding these lines to `/userdata/system/knulli.conf` (on Batocera,
`/userdata/system/batocera.conf`):

```ini
nes["NES Video Player.nes"].retroarch.network_cmd_enable=true
nes["NES Video Player.nes"].retroarch.network_cmd_port=55355
```

On plain RetroArch, set `network_cmd_enable = "true"` in `retroarch.cfg`, or
turn on *Settings → Network → Network Commands*.

Then copy `NES Video Player.nes` into your NES ROMs folder (for example
`/userdata/roms/nes/`) and refresh the game list.

Use an NES core that exposes its memory to RetroArch. FCEUmm, the default
NES core on Batocera and KNULLI, works. Memory writes are refused while
RetroAchievements hardcore mode is on.

> **Security note:** network commands have no password. While the ROM is
> running, anything on your network can write into the emulator's memory or
> send RetroArch other commands (quit, save state, and so on). Only switch
> them on for this ROM, and only on a network you trust.

## Playing video

### On the handheld (recommended)

Batocera and KNULLI already ship with Python 3 and ffmpeg. Copy
`nes_video_send.py` and `play.sh` to the device (for example to
`/userdata/system/nesvideo/`), then run:

```sh
bash /userdata/system/nesvideo/play.sh /path/to/video.mp4
bash /userdata/system/nesvideo/play.sh /path/to/video.mp4 --loop
bash /userdata/system/nesvideo/play.sh --demo
```

`play.sh` starts "NES Video Player" through EmulationStation if RetroArch
isn't already running, waits until it answers, then streams the video. If a
different game is running, it stops and asks you to quit that one first.

Run it with `bash play.sh` rather than `./play.sh`: scripts can't be run
directly from the SD card's filesystem.

### From another computer

Start "NES Video Player" on the device, then run the sender anywhere on the
same network:

```sh
python3 nes_video_send.py --host <device-ip> --selftest      # check the link
python3 nes_video_send.py --host <device-ip> --demo          # test animation
python3 nes_video_send.py --host <device-ip> movie.mp4 --loop
```

Over Wi-Fi, the occasional lost UDP reply is skipped rather than treated as an
error.

### Options

| Option | Meaning |
|---|---|
| `--host`, `--port` | Where RetroArch is listening (default `127.0.0.1:55355`) |
| `--fps N` | Frame rate, at most 30 (default 30) |
| `--loop` | Repeat the video |
| `--demo`, `--seconds N` | Play the built-in animation, optionally for N seconds |
| `--dither ordered\|fs\|none` | `ordered` (default) is fast and steady; `fs` (Floyd–Steinberg) looks better on stills but is slower and shimmers in motion; `none` uses the nearest grey |
| `--chunk N` | Bytes per network write (default 256) |
| `--selftest` | Write a test pattern into RAM, read it back, and exit |
| `--quiet` | Don't print progress |

Widescreen video is letterboxed to fit 64×48.

## How it works

### Picture format

Each 8×8 background tile shows a 2×2 block of big "pixels" (each 4×4 screen
pixels), and each of those pixels can be one of 4 greys. That gives 4⁴ = 256
possible tiles, which fill one pattern table exactly, so one byte describes
one tile:

```
bit  7 6   5 4   3 2   1 0
     ─┬─   ─┬─   ─┬─   ─┬─
      │     │     │     └── top-left pixel
      │     │     └──────── top-right pixel
      │     └────────────── bottom-left pixel
      └──────────────────── bottom-right pixel       0 = black … 3 = white
```

The picture is 32×24 tiles, so a frame is 768 bytes, stored row by row.

### RAM interface

| Address | Size | Written by | Meaning |
|---|---|---|---|
| `$0200` | 768 | sender | Frame buffer A, used for even sequence numbers |
| `$0500` | 768 | sender | Frame buffer B, used for odd sequence numbers |
| `$00F0` | 1 | sender | `SEQ`: sequence number of the newest complete frame |
| `$00F1` | 1 | NES | `ACK`: sequence number of the frame now on screen |
| `$00F8` | 4 | NES | Signature `NVP1`, so the sender can check the right ROM is running |

To send frame *n*:

1. Wait until `ACK` is *n*−1 or *n*−2 (mod 256). Otherwise the NES may still
   be copying out of the buffer that frame *n* will use.
2. Write the 768 bytes to buffer A if *n* is even, buffer B if it is odd.
3. Write *n* to `SEQ`.

If several frames arrive while the NES is busy, it skips straight to the
newest one.

### Timing

The NES can only write to video memory while the screen isn't being drawn,
and normal vertical blank is too short for 768 bytes. So the ROM makes its
own extra time:

- The picture covers scanlines 16–207. Below it is a black border made of
  opaque tiles.
- Sprite 0 sits behind that border on scanline 208. When the PPU reports the
  sprite-0 hit, the ROM switches rendering off. Everything below is black
  anyway, so nothing visible changes.
- In the 33 scanlines before vertical blank, it copies half a frame (384
  bytes) into the nametable that is *not* on screen, using fully unrolled
  `LDA abs / STA $2007` pairs (8 CPU cycles per byte). Rendering comes back
  on during vertical blank.
- After two halves it swaps nametables during vertical blank and writes `ACK`.

Two NES frames per video frame gives 30 fps, and because the visible
nametable never changes mid-frame, there is no tearing.

The sprite page is kept in cartridge work RAM at `$6000` and sent with OAM
DMA every frame. The ROM header therefore declares battery-backed work RAM,
so emulators may create a small save file for it.

## Testing

`test_local.py` runs the ROM in [nes-py](https://github.com/Kautenja/nes-py)
and writes frames straight into its RAM, with no RetroArch involved. It
checks that a test pattern appears pixel for pixel, that the ROM keeps up
with 30 fps, and that the last frame on screen matches the last one sent.

```sh
pip install nes-py
python3 test_local.py "build/NES Video Player.nes" /tmp/nesvideo-shots
```

On a real setup, `nes_video_send.py --selftest` checks that memory writes
reach the emulator.

## Limitations

- **Emulator only.** A real NES has no way to receive data like this without
  special hardware.
- **No sound.** The NES sound chip isn't used yet.
- **Resolution and colour.** 64×48 pixels in 4 greys is what fits through
  the NES's video memory bandwidth at 30 fps.
- **Frame rate.** At most 30 fps. Higher-frame-rate video is resampled by
  ffmpeg.

## Credits

Written by Claude Opus 5.5 (Anthropic's AI model), working in Claude Code
with Ladd Spencer, who directed the project and tested it on real hardware.

## License

MIT. See [LICENSE](LICENSE).
