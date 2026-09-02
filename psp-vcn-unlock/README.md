# BC250 PSP VCN unlock — mechanism, runtime recipe, and flash ladder

This package turns the "second gate" of this repo into a concrete, testable
recipe. The VCN block on the BC250 is not disabled by AGESA or by a DXE
module — it is cut out of the **PSP Secure World gasket** (`SEC_GASKET`,
PSP directory entry `0x24`), the boot-time program the PSP applies to the
SoC fabric before x86 starts. We compared the BC250 SPI dump byte-for-byte
with a working Cezanne sibling BIOS and recovered the exact missing records.
Full technical story: [`analysis/MECHANISM.md`](analysis/MECHANISM.md).

The unlock recipe has five ingredients (all taken verbatim from the donor):

1. firewall **bank 12** open (VCN instance 0), 51+5 SMN records,
2. firewall **bank 0x0e** open (VCN instance 1), 19+5 records,
3. the 61-record **fabric config tail** (NBIF bridges `0x1c760-0x1c78c`,
   DF windows `0x3a2011c=0x107ff`, `0x3a20124=0x10fff`, …),
4. the **VCN segment enable** `0x3e810: 0 → 6` (+`0x1f8a4`, `0x1f820`),
5. the wide **MMIO windows** `0x32201xx` (e.g. `0x322011c: 0x80ff → 0x103ff`),

plus **TOS_SECURITY_POLICY (0x45) mirrors** for the policy-listed registers
(`0x3a2011c`, `0x3e810`, and the `0x281` window list).

## Why not a DXE driver?

Because the core unlock and the VCN lock are different classes of problem.
The core unlock (RescueMei DXEv3) is **one SMN register** written through an
SMU message (`0x98`) from a DXE driver. VCN is a **fabric bring-up sequence**
(~170 SMN writes in clear→program→commit phase order) that the **PSP Secure
World performs before x86 exists**; by DXE time the firewall banks are
locked, and the observed symptom (VCN MMIO reads hang / `0xffffffff`) is
the fabric never having opened. If late writes could fix it, the runtime
replay below — which uses a *proven* Linux SMN write primitive — would
succeed and no driver is needed; if they can't, a DXE driver (running even
later, same locked fabric) fails for the same reason. The only robust fix
is to make the PSP itself program the fabric at boot: patch the gasket.
Details: [`analysis/MECHANISM.md §5`](analysis/MECHANISM.md).

## Two ways to test — pick per your hardware

### Path A — runtime replay (no flashing, reversible, ~10 min)

Applies one recipe level to the live system through the SMU SMN write
primitive (the same primitive that landed 1461/1461 writes in the earlier
full-gasket experiment). Power cycle = factory state back.

Requirements: Linux on the BC250, root, and
[bc250-smu-unlock](https://github.com/tpnr/bc250-smu-unlock) (set
`BC250_SMU_PATH`). Optional: `daveconde-bc250-vcn-enable`
(`BC250_VCN_PATH`) for the MMIO probe phase.

```bash
sudo BC250_SMU_PATH=/opt/bc250-smu-unlock \
     python3 recipe/replay_vcn_unlock.py --recipe recipe/vcn_unlock_recipe.json \
     --level c1
```

Levels (each adds one ingredient — run in order, one power cycle between):

| Level | Writes | Adds | Expected result |
|-------|--------|------|-----------------|
| `c1`  | 56  | bank-12 only | regression baseline: this is exactly the scope of the 26.08 community replay — writes land, MMIO stays dead |
| `b2a` | 119 | + fabric config tail + `0x3e810=6` enable | first level where VCN MMIO could come alive |
| `b2b` | 145 | + wide windows `0x32201xx` | if b2a was not enough |
| `b2c` | 169 | + bank-0e (VCN instance 1) | full recipe; touches unproven silicon (R1) |

Read the produced `<level>_result.json` (write count, SMN readback match
rate) and `<level>.mmio.json` (VCN register values). If any probe reads
something other than `0xffffffff` / a hang, **VCN is alive — report it
immediately** (see `FEEDBACK.md`).

Safety: the script snapshots and restores the six SMU registers the unlock
touches; the MMIO probe runs in a subprocess with a timeout because that
read can hard-hang the board while the fabric is closed (power cycle
recovers; results are already on disk). Reversible: power cycle.

### Supported BIOS builds

The cut gasket is **byte-identical across the entire stock lineage**
(verified against the community's publicly hosted files, hashes in
[`analysis/MECHANISM.md`](analysis/MECHANISM.md)):

| Build | sha256 | works? |
|---|---|---|
| stock P3.00 (`BC250_3.00.ROM`) | `07595ca3…` | yes — layout auto-detected, verified |
| stock P5.00 public (`Robin5.00`) | `0d6f136c…` | yes — layout auto-detected, verified |
| live P5.00 early build (this board) | `b0b51651…` (dump) | yes — original analysis target |
| P3.00-based mods (CHIPSETMENU, MeiMeiDXE) | varies | yes — their PSP region is stock |
| anything else | — | the builder refuses loudly — please report your hash |

The builder locates the gasket / policy / free hole **from the PSP
directory itself** — no per-build tables — and asserts the exact known
(cut) gasket group sizes, so a wrong or unknown dump fails before anything
is written. The runtime recipe (Path A) is build-independent for the same
reason: it applies SMN writes, and the boot-time applied state is
identical across the lineage.

### Path B — flash ladder (persistent)

Builds four BIOS images from **your own dump** and the donor, then flashes
them in order. Each level boots the PSP Secure World applying one more
ingredient — the real, boot-time path, exactly like the working sibling.

```bash
python3 flash/build_ladder_images.py --live spi.bin \
    --cezanne A3MSTX_3.70E --out images --emit-recipe recipe/vcn_unlock_recipe.json
```

| Image | Contents | Boots? | What it proves |
|-------|-----------|--------|----------------|
| `testC1_probe_gasket.bin`  | bank-12 only, policy untouched | ? | **R2 signature probe** — does the boot chain accept an edited gasket with a zeroed RSA tail? |
| `testB2a_config_enable.bin`| + config tail + enable + policy mirrors | ? | the main candidate |
| `testB2b_windows.bin`      | + windows (gasket + policy) | ? | attribution: windows layer |
| `testB2c_bank0e_full.bin`  | + bank-0e — full recipe | ? | attribution: second VCN instance |

The images are full 16 MB ROMs, so they flash through the same routes the
community already uses (see
[the community flashing guide](https://elektricm.github.io/amd-bc250-docs/bios/flashing/)):
the USB / EFI-shell method (`AfuEfix64` + `Flash.nsh`), `flashrom` (external
programmer or `-p internal`), with a hardware programmer strongly
recommended as the recovery safety net. Read
[`flash/FLASHING.md`](flash/FLASHING.md) **before** flashing anything:
dump discipline, rollback drill, flash order, and the per-step failure
attribution tree. All edits are confined to one free hole, one directory
entry + checksum, and (B2a+) the 0x45 policy container.

## What to report back

Anything you run: [`FEEDBACK.md`](FEEDBACK.md) has the template. In short —
which path, which level, the `<level>_result.json` / `SHA256SUMS.txt`, boot
outcome per image, and `dmesg`/`amdgpu_regs` output. Negative results are
just as valuable: they collapse the attribution tree.

## Honesty section (read before testing)

Proven: the static mechanism (byte-level, both images), the lineage
universality of the cut (public stock files, hash-verified), the builder
(validated on three stock builds, reproduces exact hashes), the Linux SMN
write primitive. Unknown until someone tests: **R2** — whether the
encrypted PSP bootloader verifies the gasket signature (all ladder images
deliberately ship with a zeroed RSA tail to answer exactly this), and
**R1** — whether bank `0x0e` exists on BC250 silicon (isolated to the last
step B2c only). The claim "this opens VCN" is a derived hypothesis from
the working donor, not yet a demonstrated fact — that is what this package
asks the community to test. And one more gate sits behind this one
(**R5**): even with the fabric open, the driver needs a VCN firmware image
the PSP will accept — community attempts to load VCN firmware are refused
by the PSP today, and no signed `cyan_skillfish` VCN firmware exists.
Opening the fabric is the prerequisite; the firmware battle is next.

## Credits

- `thelamer/bc250-vcn` — the power-on / domain-6 groundwork that made any
  of this reachable, and the "second gate" framing this analysis completes.
- `RescueMei/BC250-DXEv3-BIOSMOD` — the core-unlock reference (and the
  contrast case for why VCN is not a one-register unlock).
- `bc250-smu-unlock` and `daveconde-bc250-vcn-enable` — the runtime
  primitives reused by Path A.
- The dump used for the analysis: live "Robin 5.0"
  (`b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`);
  donor: `A3MSTX_3.70E` (`bf419288…`).
