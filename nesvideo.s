; ---------------------------------------------------------------------------
; NES VIDEO PLAYER - shows video frames that something outside the console
; (an emulator's memory-write interface) injects into RAM.
;
; Picture: 64x48 pixels, 4 shades of grey. Each 8x8 background tile shows a
; 2x2 block of 4x4-pixel "pixels"; the 256 tiles cover every combination, so
; one byte per tile: bits 0-1 top-left, 2-3 top-right, 4-5 bottom-left,
; 6-7 bottom-right (0 = black ... 3 = white). 32x24 tiles = 768 bytes/frame.
;
; RAM interface (all addresses CPU RAM):
;   $0200-$04FF  frame buffer A (even sequence numbers)
;   $0500-$07FF  frame buffer B (odd sequence numbers)
;   $00F0  SEQ   written by the injector after a frame is complete
;   $00F1  ACK   written by the NES: last sequence number now on screen
;   $00F8  "NVP1" signature, so the injector can check the ROM is running
;
; Protocol: write the frame into buffer (SEQ & 1 ? B : A), then write SEQ.
; Do not overwrite a buffer while the NES is still copying it: before
; writing frame n, wait until ACK is n-1 or n-2.
;
; Timing: the picture ends at scanline 208. Sprite 0 marks that line; the
; NES then turns rendering off and copies half a frame (384 bytes) into the
; hidden nametable before vblank. Two halves, then the nametables swap:
; 30 frames per second with no tearing.
; ---------------------------------------------------------------------------

.segment "HEADER"
    .byte "NES", $1A
    .byte 1                 ; 16 KB PRG
    .byte 1                 ; 8 KB CHR
    .byte $03               ; mapper 0, vertical mirroring, 8 KB work RAM at $6000
    .byte $00
    .res 8, 0

PPUCTRL   = $2000
PPUMASK   = $2001
PPUSTATUS = $2002
OAMADDR   = $2003
OAMDMA    = $4014
PPUSCROLL = $2005
PPUADDR   = $2006
PPUDATA   = $2007

OAM_RAM = $6000             ; sprite page (cartridge work RAM)

SEQ   = $F0
ACK   = $F1
MAGIC = $F8

BUF_A = $0200
BUF_B = $0500

.segment "ZEROPAGE"
nmi_count:    .res 1
display_nt:   .res 1        ; nametable on screen (0 or 1)
stage:        .res 1        ; 0 idle, 1 copy first half, 2 copy second half
cur_seq:      .res 1
cur_buf:      .res 1
flip_pending: .res 1
tmp:          .res 1
ptr:          .res 2

.segment "CODE"

reset:
    sei
    cld
    ldx #$40
    stx $4017
    ldx #$FF
    txs
    inx
    stx PPUCTRL
    stx PPUMASK
    stx $4010
    stx $4015               ; no sound
    bit PPUSTATUS
@vb1:
    bit PPUSTATUS
    bpl @vb1
    txa
@clr:
    sta $0000,x
    sta $0100,x
    sta $0200,x
    sta $0300,x
    sta $0400,x
    sta $0500,x
    sta $0600,x
    sta $0700,x
    inx
    bne @clr
@vb2:
    bit PPUSTATUS
    bpl @vb2

    ; palette
    lda #$3F
    sta PPUADDR
    lda #$00
    sta PPUADDR
    ldx #0
@pal:
    lda palette,x
    sta PPUDATA
    inx
    cpx #32
    bne @pal

    ; both nametables: idle picture + borders
    lda #$20
    jsr init_nametable
    lda #$24
    jsr init_nametable

    ldx #0                  ; sprite page: sprite 0 + 63 hidden sprites
@oam:
    lda oam_init,x
    sta OAM_RAM,x
    inx
    bne @oam

    ldx #3
@sig:
    lda signature,x
    sta MAGIC,x
    dex
    bpl @sig

    lda #$80                ; NMI on
    sta PPUCTRL

; ------------------------------------------------------------------ frame loop
main:
    lda nmi_count
@wait:
    cmp nmi_count
    beq @wait

    ; --- vertical blank ---
    lda #0                  ; sprites from a fixed page in ROM
    sta OAMADDR
    lda #>OAM_RAM
    sta OAMDMA

    lda flip_pending
    beq @noflip
    lda display_nt
    eor #1
    sta display_nt
    lda cur_seq
    sta ACK
    lda #0
    sta flip_pending
@noflip:
    bit PPUSTATUS
    lda #0
    sta PPUSCROLL
    sta PPUSCROLL
    lda display_nt
    ora #$80
    sta PPUCTRL
    lda #%00011110
    sta PPUMASK

    ; --- wait for the end of the picture ---
@s0clear:
    bit PPUSTATUS
    bvs @s0clear
    ldx #0
    ldy #12
@s0hit:
    bit PPUSTATUS
    bvs @hit
    dex
    bne @s0hit
    dey
    bne @s0hit
    jmp main                ; no hit: skip copying this frame
@hit:
    lda #0
    sta PPUMASK             ; rendering off: free access to the PPU
    jsr copy_stage
    jmp main

nmi:
    inc nmi_count
irq:
    rti

; Copy one half of the current frame into the hidden nametable.
copy_stage:
    lda stage
    bne @busy
    lda SEQ
    cmp ACK
    beq @done
    sta cur_seq
    and #1
    sta cur_buf
    lda #1
    sta stage
@busy:
    lda display_nt
    eor #1
    asl a
    asl a
    ora #$20
    sta tmp                 ; hidden nametable: $20 or $24
    bit PPUSTATUS
    lda stage
    cmp #1
    bne @second
    lda tmp
    sta PPUADDR
    lda #$40                ; row 2
    sta PPUADDR
    inc stage
    lda cur_buf
    bne @b0
    jmp copy_a0
@b0:
    jmp copy_b0
@second:
    lda tmp
    clc
    adc #1
    sta PPUADDR
    lda #$C0                ; row 14
    sta PPUADDR
    lda #0
    sta stage
    lda #1
    sta flip_pending
    lda cur_buf
    bne @b1
    jmp copy_a1
@b1:
    jmp copy_b1
@done:
    rts

; A = nametable high byte ($20/$24). Rows 0-1 black, 2-25 idle picture,
; 26-29 opaque black border (for sprite 0), then attributes.
init_nametable:
    sta tmp
    bit PPUSTATUS
    sta PPUADDR
    lda #$00
    sta PPUADDR
    ldx #64
    lda #$00
@top:
    sta PPUDATA
    dex
    bne @top
    lda #<idle_picture
    sta ptr
    lda #>idle_picture
    sta ptr+1
    ldx #3
    ldy #0
@pic:
    lda (ptr),y
    sta PPUDATA
    iny
    bne @pic
    inc ptr+1
    dex
    bne @pic
    ldx #128
    lda #$FF
@bot:
    sta PPUDATA
    dex
    bne @bot
    ldx #0
@attr:
    lda attributes,x
    sta PPUDATA
    inx
    cpx #64
    bne @attr
    rts

; Unrolled copies: 384 x (LDA abs / STA PPUDATA) = 8 cycles per byte.
.macro COPY384 src
    .repeat 384, i
        lda src+i
        sta PPUDATA
    .endrepeat
    rts
.endmacro

copy_a0: COPY384 BUF_A
copy_a1: COPY384 BUF_A+384
copy_b0: COPY384 BUF_B
copy_b1: COPY384 BUF_B+384

.segment "RODATA"
palette:
    .byte $0F,$00,$10,$30   ; bg0: black, dark grey, light grey, white
    .byte $0F,$0F,$0F,$0F   ; bg1: border (opaque but black)
    .byte $0F,$0F,$0F,$0F
    .byte $0F,$0F,$0F,$0F
    .byte $0F,$0F,$0F,$0F   ; sprites (sprite 0 is hidden behind the border)
    .byte $0F,$0F,$0F,$0F
    .byte $0F,$0F,$0F,$0F
    .byte $0F,$0F,$0F,$0F

attributes:
    .res 48, $00            ; rows 0-23
    .byte $50,$50,$50,$50,$50,$50,$50,$50   ; rows 24-25 picture, 26-27 border
    .byte $55,$55,$55,$55,$55,$55,$55,$55   ; rows 28-29 border

signature:
    .byte "NVP1"

; Sprite page copied to $6000 at start and sent by OAM DMA every frame:
; sprite 0 sits on scanline 208 behind the (opaque, black) border; all other
; sprites are off screen.
oam_init:
    .byte 207, $FF, $23, 128
    .res 252, $FF

idle_picture:
    .incbin "build/idle.bin"

.segment "VECTORS"
    .word nmi, reset, irq

.segment "CHARS"
    .incbin "build/chr.bin"
