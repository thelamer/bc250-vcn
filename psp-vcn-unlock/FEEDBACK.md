# Reporting results

Both positive and negative results matter — the ladder is designed so
every outcome collapses part of the attribution tree. Post an issue on
this repo with the template below (attach the files, don't inline big
logs).

## Environment

- Board: BC-250 (Cyan Skillfish), BIOS build (stock P3.00 `07595ca3…` /
  stock P5.00 `0d6f136c…` / an early P5.00 build / a community mod —
  name it; the builder prints the detected layout)
- SPI dump sha256 (of YOUR dump, before modification):
- Donor file used (`A3MSTX_3.70E` sha256 `bf419288…` or other):
- Programmer model (CH347A/T48/Pico-serprog/…) and flash software, or
  USB/EFI-shell / `flashrom -p internal` route:
- OS used for runtime tests (distro, kernel):

## Path A — runtime replay

For each level you ran (`c1` / `b2a` / `b2b` / `b2c`):

- level: ____ (power-cycled between levels? yes/no)
- `<level>_result.json` (attach) — key fields to mention:
  - `ok_writes` and whether it equals `n_writes`
  - `readback_match` (e.g. `37/59`)
  - `mmio_status` (exit code / TIMEOUT / skipped)
  - `any_alive` verdict
- did the board hang during the MMIO probe? did a power cycle recover?
- `dmesg` after the attempt, `lspci` diff

## Path B — flash ladder

For each image you flashed (one per boot):

- image name + sha256, and your dump's sha256
- flashed at which speed, readback verified? (yes/no)
- booted? (POST yes/no, how far: PSP debug LEDs / display / Linux)
- if booted: the §4 outputs — `mmUVD_VERSION`, `mmUVD_STATUS`,
  `mmUVD_POWER_STATUS`, `lspci`, `dmesg` amdgpu lines
- rollback to factory: confirmed hash recovered? (yes/no)

## Interpretation cheatsheet (for your own analysis)

| Result | Meaning |
|--------|---------|
| C1 doesn't boot | gasket signature enforced (R2 strict) — flash path closed |
| C1 boots, MMIO still dead | expected (bank-12 alone is the 26.08 scope) |
| B2a boots, `mmUVD_VERSION` real | **win** — full attribution data, post immediately |
| B2a bricks, C1 booted | config tail / enable / policy mirror problem |
| only B2c bricks | bank-0e absent on this silicon (R1 negative) |
| replay `readback_match` low | some SMN registers refuse runtime writes — list which (addresses are in the JSON) |
| replay writes OK, MMIO dead at every level | fabric locks at runtime — flash path is the remaining one |

## What NOT to do

- Don't flash an image built from someone else's dump.
- Don't skip the triple-dump/hash step.
- Don't run two levels back-to-back without a power cycle (recipe levels
  are cumulative by design; mixing states muddies attribution).
- Don't paste private keys/tokens/serials in the report.
