# Reporting results

## Purpose

- Both positive and negative results matter: the ladder is designed so
  that every outcome collapses part of the attribution tree.
- Post an issue on this repository using the template below. Attach the
  files; do not inline large logs.

## Environment

- Board: BC-250 (Cyan Skillfish); BIOS build (stock P3.00 `07595ca3…`,
  stock P5.00 `0d6f136c…`, an early P5.00 build, or a community mod: name
  it; the builder prints the detected layout).
- SPI dump sha256 (of your dump, before modification): ____.
- Donor file used (`A3MSTX_3.70E`, sha256 `bf419288…`, or other): ____.
- Programmer model (CH347A, T48, Pico-serprog, …) and flash software, or
  the USB/EFI-shell or `flashrom -p internal` route: ____.
- OS used for the runtime tests (distribution, kernel): ____.

## Path A: runtime replay

- For each level you ran (`c1`, `b2a`, `b2b`, `b2c`), report:
- level: ____ (power-cycled between levels: yes/no).
- `<level>_result.json` (attach), with the key fields: `ok_writes` and
  whether it equals `n_writes`; `readback_match` (e.g. `37/59`);
  `mmio_status` (exit code, `TIMEOUT`, or `skipped`); the `any_alive`
  verdict.
- Whether the board hung during the MMIO probe, and whether a power cycle
  recovered it.
- `dmesg` after the attempt, and the `lspci` diff.

## Path B: flash ladder

- For each image you flashed (one per boot), report:
- image name and sha256, and your dump's sha256.
- Flash speed; readback verified (yes/no).
- Booted (POST yes/no; how far: PSP debug LEDs, display, or Linux).
- If booted: the §4 outputs (`mmUVD_VERSION`, `mmUVD_STATUS`,
  `mmUVD_POWER_STATUS`, `lspci`, the `dmesg` `amdgpu` lines).
- Rollback to factory: original hash recovered (yes/no).

## Interpretation

- C1 does not boot: the gasket signature is enforced (R2 strict); the
  flash path is closed.
- C1 boots and MMIO stays dead: expected (bank 12 alone is the 26.08
  scope).
- B2a boots and `mmUVD_VERSION` is real: a positive result; full
  attribution data; report immediately.
- B2a does not boot while C1 booted: a configuration-tail, enable, or
  policy-mirror problem.
- Only B2c does not boot: bank `0x0e` is absent on this silicon (R1
  negative).
- Replay `readback_match` is low: some SMN registers refuse runtime
  writes; list which (the addresses are in the JSON).
- Replay writes land and MMIO stays dead at every level: the fabric locks
  at runtime; the flash path is the remaining one.

## Rules

- Do not flash an image built from someone else's dump.
- Do not skip the triple-dump/hash step (§0 of `FLASHING.md`).
- Do not run two levels back-to-back without a power cycle: the recipe
  levels are cumulative by design, and mixing states invalidates the
  attribution.
- Do not paste private keys, tokens, or serial numbers into the report.

## 2026-09-02 — Artem Artem — level c1 — stock P3.00 / PMFW 88.6.0

- Node: Path A -> c1 -> "first closed-bank write wedges SMU (mem64)".
- ok_writes: 0; WRITE FAIL[0] group 0x201 0x0900c234; Q3 0x2C timeout.
- unlock() works (gate 0xFD -> unlocked), SMU survives.
- Also verified: mem64 passes full 32-bit SMN addresses (0x0115A870 reads
  fine; non-responding fabric ranges wedge); fw-window 0x28/0x29 gives no
  access; raw config 0xB8/0xBC hard-hangs the machine.
- Confirms the closed-fabric model; Path A falsified for bank 12.
- Action for tester: stop Path A; Path B (flash ladder) unaffected.
