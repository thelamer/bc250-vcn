# Flashing the ladder: protocol

## Flash routes

- Three routes exist, in the order the community already knows them: the
  USB/EFI-shell method, `flashrom` from the running OS, and a hardware
  programmer (CH347 or a Raspberry Pi Pico with serprog).
- The complete community guide, including the 5V-trap warning for black
  CH341A programmers and the `BIOS_A1` versus `SIO1` chip identification,
  is maintained at
  https://elektricm.github.io/amd-bc250-docs/bios/flashing/ and applies to
  these images unchanged: they are full 16 MB ROMs.
- A hardware programmer is the only route that recovers a board that no
  longer POSTs; the board has no second flash chip and no firmware
  capsule recovery. The dump discipline and the rollback drill below
  therefore assume a hardware programmer.

## 0. Dump discipline (mandatory, before anything else)

- Dump with a programmer (clip on, board unpowered, PSU in standby; never
  dump a running board) or from the running OS (`flashrom -p internal`):

```bash
sudo flashrom -p ch347_spi -r spi1.bin     # three times
sudo flashrom -p ch347_spi -r spi2.bin
sudo flashrom -p ch347_spi -r spi3.bin
sha256sum spi1.bin spi2.bin spi3.bin       # must be identical
```

- If the three hashes differ, fix the clip/flash contact and repeat; do
  not proceed. A corrupted dump is the most common cause of a failed
  modified-BIOS flash (the image was corrupt before the modification).
- Keep `spi1.bin` as `factory.bin`: it is the rollback image and the
  input for the builder. Copy it off the machine.
- A live dump almost never equals a pristine stock file hash: the board
  writes NVRAM/setup state, and at least two different P5.00 stock builds
  are in circulation (AGESA `46.1.2.211126` early and `46.1.2.220426`
  late). The PSP region is what matters, and the cut gasket inside it is
  byte-identical across the verified stock lineage (P3.00 `07595ca3…`,
  public P5.00 `0d6f136c…`, the analyzed live build `b0b51651…`).
- The builder auto-detects the layout from the PSP directory and asserts
  the exact known cut gasket. If it refuses your dump, your board runs
  something genuinely unknown: report the hash (see `FEEDBACK.md`) and do
  not proceed.

## 1. Build and verify the images

```bash
python3 build_ladder_images.py --live factory.bin \
    --cezanne A3MSTX_3.70E --out images
sha256sum images/*.bin
```

- The builder prints the detected layout and validates every image
  in-process (6/9/11/12 checks per image).
- Expected hashes for the analyzed live build (early P5.00, `b0b51651…`,
  with donor `bf419288…`):

```
3310729be79048b8a6489f71b825a969dcabed688fb980d13d384f0f99627146  testC1_probe_gasket.bin
526ff0a732bed68cbe8cc0da0e95adef3273c5d6eb07405c01efec79385f459c  testB2a_config_enable.bin
fba0dda0c1938ffc24780132a04eef46245fe73b62251fc197d6a29135cfccc3  testB2b_windows.bin
7f196323ed2c9cdd4f237dda779c60b098ea0b430d7c9784a42bcda0b3b4a2b3  testB2c_bank0e_full.bin
```

- Your image hashes differ from these if your dump differs (different
  build, NVRAM, settings); that is expected, and the builder's own
  validation is the authority. If validation fails or the layout is
  refused, stop and report.
- Each image differs from your dump only in: the free hole after the last
  PSP blob (the merged gasket; `0x9dc240` on the builds verified so far),
  one directory entry (`0x24`) plus the directory checksum, and, from B2a
  up, the `0x45` policy container. Everything else is byte-identical,
  which the builder validates before writing anything.

## 2. Rollback drill (do it before the first flash of a modified image)

- Flash `factory.bin` back, dump, hash, and confirm you get the original
  hash.
- The drill verifies that your write path round-trips before any risk is
  taken. Perform it before the first flash of a modified image.

## 2a. Flashing routes (community-standard)

- USB / EFI shell (no programmer): format a FAT32 stick with the
  community EFI kit (`AfuEfix64.efi` + `Flash.nsh`), copy the ladder image
  onto the stick renamed to `Robin5.00`, boot to the EFI shell (all
  drives unplugged), `blk0:`, `Flash.nsh`, wait, power off, remove the
  stick, clear CMOS (battery out 60 s). Details and warnings: the
  community guide linked at the top.
- AFU tool boundary (checked against the official AMI Aptio 5.x AFU User
  Guide, pp. 10-11, 21): `Flash.nsh` runs `AfuEfix64.efi Robin5.00 /p /b
  /n /k /x /rlc:e`, and none of those flags write non-BIOS regions of the
  chip — only `/RLC:M` reprograms the whole ROM including the PSP area.
  Treat the EFI route as BIOS-region-only: an experiment whose payload
  lives in the PSP region (the ladder's gasket hole, a policy-container
  edit) must go through a hardware programmer or `flashrom -p internal`,
  or it silently tests nothing.
- `flashrom` from the running OS (advanced): back up twice, diff the 64 KB
  blocks first, write only differing regions with a layout file, and
  verify the read-back hash before rebooting. The community guide's
  `flashrom -p internal` section applies unchanged.
- Hardware programmer (CH347 / Pi Pico serprog): full-chip write +
  read-back; the only route that also works for recovery and for the dump
  discipline.
- Whichever route: one image at a time, full 16 MB, verify after write,
  and the per-step observation protocol of §3.

## 3. Flash order and per-step attribution

- One image at a time, full 16 MB, verify-after-write (programmer
  readback or a post-flash dump + hash).
- After each image: unclip, reassemble, boot, observe, note, power off
  for the next step.
- Step 1, `testC1_probe_gasket.bin`: if it boots, R2 is answered
  "signature not enforced"; continue to B2a; a reflash is not needed
  (C1 ⊂ B2a). If it does not boot, gasket edits are rejected (R2 strict):
  reflash `factory.bin`; the flash path is closed until signing is
  solved; report.
- Step 2, `testB2a_config_enable.bin`: if it boots, check verification
  (§4); if VCN is alive, done; else continue. If it does not boot (after
  C1 booted), the failure points at the configuration-tail/enable
  ingredient or the policy mirror: report which, reflash `factory.bin`
  (or C1 to keep the probe result), stop, and roll back; do not try
  B2b/B2c, because they contain B2a and will fail for the same reason.
- Step 3, `testB2b_windows.bin`: if it boots and VCN is alive, done (the
  windows were the missing layer); if it boots and VCN is not alive,
  continue; if it does not boot, the missing piece is bank `0x0e` or out
  of reach: go to B2c with reduced expectations.
- Step 4, `testB2c_bank0e_full.bin`: if VCN is alive, the full recipe
  works; if it boots but VCN is not alive, the fabric state on this
  silicon differs from the donor: report everything; if it does not boot,
  a bank-`0x0e` data abort killed the boot (R1 negative: no second VCN
  instance on BC250): roll back and report.

Failure attribution tree (boot/no-boot):

```
C1 fails        → R2 strict (gasket signature enforced) — flash path closed
C1 boots, B2a fails  → config tail / enable / policy mirror incompatible
B2a boots, B2b fails→ window layer incompatible
B2b boots, B2c fails→ bank-0e absent (R1) — abort-on-error TOS semantics
all boot, no VCN    → fabric state differs from donor; runtime probes needed
any level boots + VCN MMIO alive → positive result: collect everything (§4), report
```

## 4. Verification ladder (after each successful boot)

- Boot Linux with `amdgpu` blacklisted (`amdgpu.blacklist=1` or
  `modprobe.blacklist=amdgpu`) to prevent the driver from grabbing a
  half-open device, then:

```bash
# registers (dword offsets in the VCN segments)
amdgpu_regs ... mmUVD_VERSION mmUVD_STATUS mmUVD_POWER_STATUS
# dmesg
dmesg | grep -Ei 'vcn|amdgpu|amd'
lspci -nn | grep -i 1002
```

- `mmUVD_VERSION` reads a real value (not `0xffffffff`, not a hang): the
  VCN block is on the bus.
- `mmUVD_POWER_STATUS` transitions: the power gating is open.
- Then un-blacklist `amdgpu` and check whether the driver binds.
- Record the outputs: they are the data other people need (see
  `FEEDBACK.md`).

## 5. Brick recovery

- If the board does not POST after an image: clip on, flash
  `factory.bin`, verify, boot. The failure is in the PSP's gasket
  application; nothing here touches the reset vector or the main x86
  firmware regions, so a failed ladder image fails in the PSP stage, not
  as a deep brick.
- Without a CH347: a Raspberry Pi Pico with the serprog firmware +
  `flashrom` is a proven recovery route on this exact board
  (community-verified after a failed flash); same clip, same chip
  (`BIOS_A1`), 3.3 V logic.
- If the dump itself was bad (§0 skipped), you may have destroyed the
  only copy; this is why §0 exists.
