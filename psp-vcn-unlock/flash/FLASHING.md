# Flashing the ladder — protocol

Three ways to flash, in the order the community already knows them:
the USB/EFI-shell method, `flashrom` from the running OS, and a hardware
programmer (CH347 or a Pi Pico with serprog). The full community guide —
including the 5V-trap warning for black CH341A programmers and the
`BIOS_A1` vs `SIO1` chip identification — is maintained at
https://elektricm.github.io/amd-bc250-docs/bios/flashing/ and applies to
these images unchanged: they are full 16 MB ROMs.

**A hardware programmer is still strongly recommended as the safety
net** before you flash anything: it is the only way to recover a board
that no longer POSTs, and it is what you need for the dump/rollback
discipline below. There is no second BIOS chip and no capsule recovery
on this board.

## 0. Dump discipline (mandatory, before anything else)

With a programmer (clip on, board **unpowered**, PSU in standby is fine —
do not dump a running board) or from the running OS
(`flashrom -p internal`):

```bash
sudo flashrom -p ch347_spi -r spi1.bin     # three times
sudo flashrom -p ch347_spi -r spi2.bin
sudo flashrom -p ch347_spi -r spi3.bin
sha256sum spi1.bin spi2.bin spi3.bin       # must be identical
```

If the hashes differ, fix the clip/flash contact — do not proceed. A
corrupted dump is the #1 cause of "my modded BIOS bricked" (it was
corrupt before you modded it).

Keep `spi1.bin` as `factory.bin` — this is your rollback and the input
for the image builder. Copy it off the machine.

A **live** dump almost never equals a pristine stock file hash: the
board writes NVRAM/setup state, and there are at least two different
P5.00 stock builds in the wild (AGESA `46.1.2.211126` early and
`46.1.2.220426` late). That is fine. What matters is the PSP region, and
the cut gasket inside it is **byte-identical across the verified stock
lineage** (P3.00 `07595ca3…`, public P5.00 `0d6f136c…`, the analyzed
live build `b0b51651…`). The builder auto-detects the layout from the
PSP directory and asserts the exact known (cut) gasket — if it refuses,
your board runs something genuinely unknown: report the hash (see
`FEEDBACK.md`), do not proceed.

## 1. Build and verify the images

```bash
python3 build_ladder_images.py --live factory.bin \
    --cezanne A3MSTX_3.70E --out images
sha256sum images/*.bin
```

The builder prints the detected layout and validates every image
in-process (6/9/11/12 checks per image). Expected hashes for the
analyzed live build (early P5.00, `b0b51651…` + donor `bf419288…`):

```
3310729be79048b8a6489f71b825a969dcabed688fb980d13d384f0f99627146  testC1_probe_gasket.bin
526ff0a732bed68cbe8cc0da0e95adef3273c5d6eb07405c01efec79385f459c  testB2a_config_enable.bin
fba0dda0c1938ffc24780132a04eef46245fe73b62251fc197d6a29135cfccc3  testB2b_windows.bin
7f196323ed2c9cdd4f237dda779c60b098ea0b430d7c9784a42bcda0b3b4a2b3  testB2c_bank0e_full.bin
```

Your hashes will differ if your dump differs (different build, NVRAM,
settings) — that is expected; the builder's own validation is the
authority. If validation fails or the layout is refused, stop and
report.

Each image differs from your dump only in: the free hole after the
last PSP blob (the merged gasket; `0x9dc240` on the builds verified so
far), one directory entry (`0x24`) + the directory checksum, and — from
B2a up — the `0x45` policy container. Everything else is byte-identical,
which the builder validates before writing anything.

## 2. Rollback drill (do it before the first risky flash)

Flash `factory.bin` back, dump, hash — confirm you get the original
hash. Now you know your write path round-trips. This is the single most
valuable five minutes of the whole procedure.

## 2a. Flashing routes (community-standard)

- **USB / EFI shell** (no programmer): format a FAT32 stick with the
  community EFI kit (`AfuEfix64.efi` + `Flash.nsh`), copy the ladder
  image onto the stick **renamed to `Robin5.00`**, boot to the EFI shell
  (all drives unplugged), `blk0:`, `Flash.nsh`, wait, power off, remove
  the stick, **clear CMOS** (battery out 60 s). Details and warnings:
  the community guide linked at the top.
- **flashrom from the running OS** (advanced): back up twice, diff the
  64 KB blocks first, write only differing regions with a layout file,
  verify the read-back hash before rebooting. The community guide's
  `flashrom -p internal` section applies unchanged.
- **Hardware programmer** (CH347 / Pi Pico serprog): full-chip write +
  read-back. The only route that also works for recovery and for the
  dump discipline.

Whichever route: one image at a time, full 16 MB, verify after write,
and the per-step observation protocol below.

## 2. Rollback drill (do it before the first risky flash)

Flash `factory.bin` back, dump, hash — confirm you get the original
hash. Now you know your write path round-trips. This is the single most
valuable five minutes of the whole procedure.

## 3. Flash order and per-step attribution

One image at a time, full 16 MB, verify-after-write (programmer readback
or a post-flash dump + hash). After each image: unclip, reassemble, boot,
observe, note, power off for the next step.

| Step | Image | If it boots | If it does NOT boot |
|------|-------|--------------|---------------------|
| 1 | `testC1_probe_gasket.bin` | **R2 answered: signature not enforced.** Continue to B2a. Reflash not needed (C1 ⊂ B2a). | Gasket edits are rejected (R2 strict) → STOP: reflash `factory.bin`; the flash path is closed until signing is solved. Report. |
| 2 | `testB2a_config_enable.bin` | Check verification (§4). If VCN alive → done. Else continue. | B2a-only failure (after C1 booted) points at the config-tail/enable ingredient or the policy mirror — report which, reflash `factory.bin` (or C1 to keep the probe result), then try B2b to test the window layer anyway? **No — if B2a bricks, B2b/B2c will too** (they contain B2a). Stop, report, rollback. |
| 3 | `testB2b_windows.bin` | If VCN alive → done (windows were the missing layer). Else continue. | implies the missing piece is bank-0e or out of reach — go to B2c with reduced expectations |
| 4 | `testB2c_bank0e_full.bin` | If alive → full recipe works. If not alive but boots: fabric state on this silicon differs from the donor; report everything | bank-0e data abort killed the boot (R1 negative — no second VCN instance on BC250). Rollback; report. |

Failure attribution tree (boot/no-boot):

```
C1 fails        → R2 strict (gasket signature enforced) — flash path closed
C1 boots, B2a fails  → config tail / enable / policy mirror incompatible
B2a boots, B2b fails→ window layer incompatible
B2b boots, B2c fails→ bank-0e absent (R1) — abort-on-error TOS semantics
all boot, no VCN    → fabric state differs from donor; runtime probes needed
any level boots + VCN MMIO alive → WIN: collect everything (§4), report
```

## 4. Verification ladder (after each successful boot)

Boot Linux with `amdgpu` blacklisted to avoid it grabbing a half-open
device (`amdgpu.blacklist=1` or `modprobe.blacklist=amdgpu`), then:

```bash
# registers (dword offsets in the VCN segments)
amdgpu_regs ... mmUVD_VERSION mmUVD_STATUS mmUVD_POWER_STATUS
# dmesg
dmesg | grep -Ei 'vcn|amdgpu|amd'
lspci -nn | grep -i 1002
```

- `mmUVD_VERSION` reads a real value (not `0xffffffff`, not a hang) →
  VCN block is on the bus.
- `mmUVD_POWER_STATUS` transitions → power gating is open.
- Then un-blacklist amdgpu and check whether the driver binds.

Record the outputs — they are the data other people need (see
`FEEDBACK.md`).

## 5. Brick recovery

- Board does not POST after an image: clip on, flash `factory.bin`,
  verify, boot. The failure is in the PSP's gasket application — nothing
  here touches the reset vector or the main x86 firmware regions, so a
  "bad" ladder image fails in the PSP stage, not as a deep brick.
- No CH347? A Raspberry Pi Pico with the `serprog` firmware + `flashrom`
  is a proven recovery route on this exact board (community-verified
  after a bad flash): same clip, same chip (`BIOS_A1`), 3.3 V logic.
- If the dump itself was bad (§0 skipped): you may have destroyed the
  only copy — this is why step 0 exists.
