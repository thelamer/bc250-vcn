# BC250 PSP VCN unlock: mechanism, runtime recipe, and flash ladder

## Purpose

- This package converts the repository's "second gate" into a testable
  recipe. It contains a static mechanism analysis, a no-flash runtime
  recipe, and a flash-image ladder.
- The VCN block of the BC250 is not disabled by AGESA or by a DXE module;
  it is cut out of the PSP Secure World gasket (`SEC_GASKET`, PSP
  directory entry `0x24`). The gasket is the boot-time program the PSP
  applies to the SoC fabric before x86 starts.
- A byte-for-byte comparison of the BC250 SPI dump with a working Cezanne
  sibling BIOS recovered the exact missing records. The complete analysis
  is in [`analysis/MECHANISM.md`](analysis/MECHANISM.md).

## The recipe

- Ingredient 1, firewall bank 12 (VCN instance 0): 51 + 5 SMN records.
- Ingredient 2, firewall bank `0x0e` (VCN instance 1): 19 + 5 records.
- Ingredient 3, fabric configuration tail: 61 records covering the NBIF
  bridges (`0x1c760-0x1c78c`) and the DF windows
  (`0x3a2011c=0x107ff`, `0x3a20124=0x10fff`, …).
- Ingredient 4, VCN segment enable: `0x3e810: 0 → 6`, plus `0x1f8a4` and
  `0x1f820`.
- Ingredient 5, wide MMIO windows `0x32201xx`: e.g.
  `0x322011c: 0x80ff → 0x103ff`.
- Every ingredient is taken verbatim from the donor.
- A sixth element is a consistency requirement, not a gasket edit: the
  `TOS_SECURITY_POLICY` (`0x45`) mirrors for the policy-listed registers
  (`0x3a2011c`, `0x3e810`, the `0x281` window list).

## Why not a DXE driver

- The core unlock and the VCN lock are problems of different classes.
  The core unlock ([RescueMei DXEv3](https://github.com/RescueMei/BC250-DXEv3-BIOSMOD))
  is one SMN register written through SMU message `0x98` from a DXE
  driver.
- VCN is a fabric bring-up sequence: approximately 170 SMN writes in
  clear→program→commit phase order, performed by the PSP Secure World
  before x86 starts. By DXE time the firewall banks are locked.
- The observed symptom (VCN MMIO reads hang, or return `0xffffffff`) is
  the never-opened VCN fabric itself.
- If late writes could open the VCN fabric, the runtime recipe below
  (which uses a proven Linux SMN write primitive) would succeed, and no
  driver is needed. If late writes cannot open it, a DXE driver (running
  later, with the same locked VCN fabric) fails for the same reason.
- The robust fix is to have the PSP program the VCN fabric at boot:
  patching the gasket. Details:
  [`analysis/MECHANISM.md` §5](analysis/MECHANISM.md).

## Supported BIOS builds

- The cut gasket is byte-identical across the entire stock lineage
  (verified against the community's publicly hosted files; hashes in
  [`analysis/MECHANISM.md`](analysis/MECHANISM.md)).
- Stock P3.00 (`BC250_3.00.ROM`, sha256 `07595ca3…`): supported; the
  layout is auto-detected and the build is verified.
- Stock P5.00 public (`Robin5.00`, sha256 `0d6f136c…`): supported; the
  layout is auto-detected and the build is verified.
- Live P5.00 early build (the analysis input, sha256 `b0b51651…`):
  supported; the original analysis target.
- P3.00-based mods (CHIPSETMENU, MeiMeiDXE): supported; their PSP region
  is stock.
- Any other build: the builder refuses it; report your dump's hash (see
  `FEEDBACK.md`).
- The builder locates the gasket, the policy container, and the free hole
  from the PSP directory itself and asserts the exact known group sizes
  of the cut gasket. A wrong or unknown dump therefore fails before
  anything is written.
- The runtime recipe is build-independent for the same reason: the
  boot-time applied state is identical across the stock lineage, and the
  recipe applies SMN writes to that state.

## Path A: runtime recipe (no flash, reversible, ~10 minutes)

- The replay script applies one recipe level to the live system through
  the SMU secure-access SMN write primitive (Q3 0x2A/0x2B/0x2C after the
  Q3 0x27 unlock). Expect the FIRST closed-bank write (bank 12, c1
  level) to time out and wedge the SMU mailbox on a stock board: that
  outcome confirms the closed-fabric model. A power cycle restores the
  factory state.
- Requirements: Linux on the BC250, root, and
  [bc250-smu-unlock](https://github.com/rw-r-r-0644/bc250-smu-unlock)
  (set `BC250_SMU_PATH`). Optional:
  [daveconde/bc250-vcn-enable](https://github.com/daveconde/bc250-vcn-enable)
  (`BC250_VCN_PATH`) for the MMIO probe phase.

```bash
sudo BC250_SMU_PATH=/opt/bc250-smu-unlock \
     python3 recipe/replay_vcn_unlock.py --recipe recipe/vcn_unlock_recipe.json \
     --level c1
```

- Level `c1` (56 writes): bank 12 only; the regression baseline, exactly
  the scope of the 26.08 community replay (writes land, MMIO stays dead).
- Level `b2a` (119 writes): adds the fabric configuration tail and the
  `0x3e810=6` enable; the first level at which VCN MMIO can become
  readable.
- Level `b2b` (145 writes): adds the wide windows `0x32201xx`; tests
  whether `b2a` was insufficient.
- Level `b2c` (169 writes): adds bank `0x0e` (VCN instance 1); the
  complete recipe; touches unproven silicon (R1).
- Each level adds one ingredient; run the levels in order, one power
  cycle between them.
- Read the produced `<level>_result.json` (write count, SMN readback
  match rate) and `<level>.mmio.json` (VCN register values). Any probe
  value other than `0xffffffff`, or any read that does not hang, is a
  positive result; report it immediately (see `FEEDBACK.md`).
- Safety properties: the script snapshots and restores the six SMU
  registers the unlock touches; the MMIO probe runs in a subprocess with
  a timeout, because that read can hard-hang the board while the VCN
  fabric is closed (a power cycle recovers the board; the results are
  already on disk). Reversibility: a power cycle restores the factory
  state.

## Path B: flash ladder (persistent)

- The builder produces four BIOS images from your own dump and the
  donor; the images are flashed and booted in order. Each level boots the
  PSP Secure World applying one more ingredient: the boot-time path,
  identical to the working sibling.

```bash
python3 flash/build_ladder_images.py --live spi.bin \
    --cezanne A3MSTX_3.70E --out images --emit-recipe recipe/vcn_unlock_recipe.json
```

- `testC1_probe_gasket.bin` (bank 12 only, policy untouched): the R2
  signature probe (does the boot chain accept an edited gasket with a
  zeroed RSA tail?).
- `testB2a_config_enable.bin` (adds the configuration tail, the enable,
  and the policy mirrors): the primary test image of the ladder.
- `testB2b_windows.bin` (adds the windows, gasket and policy):
  attribution of the window layer.
- `testB2c_bank0e_full.bin` (adds bank `0x0e`; the complete recipe):
  attribution of the second VCN instance.
- The boot outcome of every image is unknown until tested (see the
  honesty section).
- The images are full 16 MB ROMs and flash through the community-standard
  routes (USB/EFI shell, `flashrom`, hardware programmer); see the
  [community flashing guide](https://elektricm.github.io/amd-bc250-docs/bios/flashing/).
- Read [`flash/FLASHING.md`](flash/FLASHING.md) before flashing anything:
  dump discipline, rollback drill, flash order, and the per-step failure
  attribution tree.
- All edits are confined to one free hole, one directory entry plus its
  checksum, and (from B2a) the `0x45` policy container.

## What to report

- Report anything you run through [`FEEDBACK.md`](FEEDBACK.md) (the
  template): which path, which level, the `<level>_result.json` or
  `SHA256SUMS.txt`, the boot outcome per image, and the
  `dmesg`/`amdgpu_regs` output.
- Negative results carry the same value as positive ones: each collapses
  part of the attribution tree.

## Honesty (read before testing)

- Proven: the static mechanism (byte-level, both images); the lineage
  universality of the cut (public stock files, hash-verified); the
  builder (validated on three stock builds, reproduces exact hashes);
  the Linux SMN write primitive.
- Unknown until tested: R2 (whether the encrypted PSP bootloader verifies
  the gasket signature; every ladder image deliberately ships with a
  zeroed RSA tail to answer exactly this) and R1 (whether bank `0x0e`
  exists on BC250 silicon; isolated to the last step B2c).
- The claim "this opens VCN" is a hypothesis derived from the working
  donor, not a demonstrated fact; testing it is the purpose of this
  package.
- One further gate follows (R5): with the VCN fabric open, the driver
  still needs a VCN firmware image the PSP accepts. Community attempts to
  load VCN firmware are refused by the PSP today, and no signed
  `cyan_skillfish` VCN firmware exists. Opening the VCN fabric is the
  prerequisite; the firmware question is the next step.

## Credits

- `thelamer/bc250-vcn`: the power-on and domain-6 groundwork that made
  this analysis reachable, and the "second gate" framing this analysis
  completes.
- `RescueMei/BC250-DXEv3-BIOSMOD`: the core-unlock reference and the
  contrast case showing that VCN is not a one-register unlock.
- `bc250-smu-unlock` and `daveconde/bc250-vcn-enable`: the runtime
  primitives reused by Path A.
- Analysis input: the live "Robin 5.0" dump (sha256
  `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`);
  donor: `A3MSTX_3.70E` (sha256 `bf419288…`).

## 🙏 Нужны тестеры с программатором

Механизм доказан статически, рецепт собран, но два вопроса решаются только
прошивкой. Если у тебя есть CH347/CH341A и 20 минут — прогони лестницу по
инструкции **[flash/FLASH-STEP-BY-STEP.md](flash/FLASH-STEP-BY-STEP.md)**
(«по-человечески»: дамп ×3 → откат-дрель → C1 → по дереву). Риск плате нулевой
(всегда возвращаешь свой дамп), а каждый отчёт двигает проект.

Также ищем **дампы 16 МБ**: другие версии BIOS BC-250 (P1/P2/P4), retail Cezanne
и — главное — любой BC-250, где VCN/запись видео уже работает.
