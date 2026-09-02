# The BC250 VCN lock: complete mechanism

This document explains, at the register level, why the BC250 (Cyan Skillfish)
ships with its VCN (video core) disabled, what exactly is missing compared
to a working Cezanne sibling BIOS, and how the unlock recipe was derived.
Everything here is backed by byte-level analysis of a live BC250 SPI dump
("Robin 5.0", sha256 `b0b51651…`) and a donor BIOS from the working sibling
board family (Cezanne `A3MSTX_3.70E`, sha256 `bf419288…`).

## 1. Where the lock lives

The BC250's x86 cores are not what gates the VCN. The gate is applied by the
**AMD PSP Secure World** before the first x86 instruction runs:

```
16MB SPI flash
  └─ $PSP directory @ 0x8e0000  (19 entries, fletcher32-checked)
       ├─ 0x01 …  encrypted bootloader (BL) → boots the PSP itself
       ├─ 0x24 …  SEC_GASKET        ← THE PROGRAM
       ├─ 0x45 …  TOS_SECURITY_POLICY ← THE MIRROR OF EXPECTED STATE
       └─ …      (PSP firmware, TrustOS/TOS, key blobs, microcode …)
                         │
   PSP Secure World (TOS) applies the gasket via SMN writes
   (TOS syscall 0x7C → SMN write primitive, abort-on-error semantics)
                         │
                         ▼
              x86 AGESA / DXE / OS boot  ← far too late to fix anything here
```

The **SEC_GASKET** (directory entry `0x24`) is a container of
*groups*:

```
$PS1 container:  0x100 header (sizes, sha256(body) @ +0xd0, RSA tail)
                 body: 0x40-byte table header, then groups:
                 { u32 type; u32 count; (u32 smn_addr; u32 value) × count }
```

Each record is one 32-bit write into the **SMN** (System Management
Network) address space — the same space that holds Northbridge/DF/SMU
configuration on AMD platforms. The Secure World walks the groups at boot
and programs the SoC fabric: firewall banks, Data Fabric windows, NBIF
(PCIe/NBIF root complex) bridges, segment enables, MMIO windows.

The live BC250 gasket has five groups: `0x201` (1230 records), `0x203`
(31), `0x210` (13), `0x280` (100), `0x281` (31). The donor (working) BIOS
carries the same group system, but with VCN records present. **The BC250
gasket is the donor gasket with every VCN-relevant record cut out.** No
other structural difference was found.

### The cut is universal across the whole stock lineage

The community's publicly hosted stock builds were compared
byte-for-byte. All three carry the **byte-identical cut gasket**
(sha256 `b365d5b1…` over the 0x2e50-byte container @ `0x982000`) and
byte-identical policy bodies:

| Build | sha256 | AGESA | notes |
|---|---|---|---|
| stock P3.00 | `07595ca3aecf8a4caa28a397b5298f3946a1b769f87b16f67adc369c3f69045c` | — | PSP region byte-identical to the live P5.00-early dump |
| stock P5.00 (late) | `0d6f136cb120cf3b2de26d5c4d7f255604fdbf4b9442af5ba55419b95b89aa82` | `46.1.2.220426` | policy blob shifted to `0x9cab00`, hole to `0x9dc940` |
| live P5.00 (early) | `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608` | `46.1.2.211126` | the board analyzed here |

P3.00-based community mods (CHIPSETMENU, MeiMeiDXE) only touch the DXE/NVRAM
regions, so their PSP region is stock and the same gasket is present. In
other words: **every stock BC250 board ships the same VCN cut**, and the
recipe below applies to the whole lineage. The image builder locates the
gasket/policy/hole from the PSP directory itself and refuses unknown
layouts.

## 2. What was cut: the five ingredients

| # | Ingredient | Group(s) | What it does | BC250 | Donor |
|---|-------------|----------|--------------|-------|-------|
| 1 | Firewall bank `0x0900C000-0x0900CFFF` (bank 12, VCN instance 0) | `0x201` + phase records in `0x280` | opens the protection windows around the VCN0 SMN block (unlock sequence: phase reg `0x234` clear → program `0x910/0x914/0x930/0xb80` + 46 more → commit `0x234=1`) | **absent** | 51 + 5 records |
| 2 | Firewall bank `0x0900E000-0x0900EFFF` (bank 0x0e, VCN instance 1) | `0x201` + `0x280` | same for the second VCN instance | **absent** | 19 + 5 records |
| 3 | Fabric config tail (61 records) | `0x280` | NBIF bridge enables `0x01c760-0x01c78c`, Data-Fabric MMIO windows `0x3a2011c=0x107ff`, `0x3a20124=0x10fff`, tops `0x3a20120/0x3a20128=0xffff0000`, mirror `0x3d201xx`, zero table | 2 records only (`0x3a2011c=0x87ff`, `0x3a20120=0xffff0000`) — the VCN windows are closed | full 61-record tail |
| 4 | VCN segment enable | `0x210` | `0x3e810`: **0 → 6** (VCN_SEG enable), `0x1f8a4=0xb`, `0x1f820=0x185103` | `0x3e810 = 0` — VCN segment disabled | enabled |
| 5 | Wide MMIO windows `0x32201xx` | `0x203` + `0x281` | window base/mask pairs; e.g. `0x322011c`: `0x80ff` → `0x103ff`, tops `0x3220120/28/30/38=0xffff0000` | narrow windows | donor window set |

A sixth element is not a gasket edit but a consistency requirement: the
**TOS_SECURITY_POLICY** (entry `0x45`). Its body is a group table in the
*same schema* (group count word at +0, groups from +0x40) and it mirrors
the expected applied state — for the live dump it is byte-identical to the
gasket for groups `0x210/0x280/0x281`. Bank-12/bank-0e registers are *not*
policy-listed, so ingredient 1 alone needs no policy change; ingredients 3
and 4 touch policy-listed registers (`0x3a2011c`, `0x3e810`), and ingredient
5 touches the `0x281` window list, so the policy body is patched in place
to match (values only; container size unchanged so the directory is not
touched).

## 3. Who executes the gasket (TOS analysis)

Reversing the extracted TrustOS body (Thumb-2, the unencrypted part of the
PSP firmware) established the execution model:

* **TOS syscall `0x7C` (case `0x4D28`) is an SMN write primitive**:
  `r0` = SMN address, `r1` = value, `r2` = width (byte/half/word). It writes
  through a 1 MB window port (`0x2FCC` → virtual `0x01000000 | port<<20`)
  with an allow-list filter (SMN < `0x03700000`, `[0x03800000,0x03900000)`,
  ≥ `0x03A00000`). An out-of-range write causes a **data abort — there is
  no silent skip**.
* The `DRIVER_ENTRIES` stage table walks stages `0x211 → 0x214 → 0x215 →
  0x221 → 0x222 → 0x284` in code order, and **the first failed write aborts
  the stage**.
* The executor that walks gasket groups `0x201/0x280/0x281` itself is in
  the **encrypted bootloader** — outside every file we can currently
  decrypt. This is the one part of the chain that remains inferred from
  behavior rather than read from code.
* No signature verification exists inside the TOS body — the only generic
  `$PS1` blob loader found just checks sizes. Whether the **encrypted
  bootloader** enforces the gasket's RSA tail before applying it is unknown
  from static analysis. This is open question **R2** (see §6) and the
  reason the flash ladder starts with a signature probe (C1).

## 4. Why earlier attempts failed

* **56-record runtime replay (community, 2026-08-26):** replayed only
  ingredient 1 (bank-12, 51+5 records). All writes landed, but VCN MMIO
  stayed dead — exactly what the recipe predicts: without the fabric
  config tail (3), the segment enable (4) and the windows (5), the bridges
  to the VCN block are never opened. The `c1` level of the runtime recipe
  reproduces this test 1:1 as a regression baseline.
* **"Second gate" after CPU/core unlock:** the core unlock (RescueMei
  DXEv3 style) is a *single SMN register write* delivered via SMU message
  `0x98` from a DXE driver — it works because a core enable is one leaf
  register. VCN is not one register; it is a *fabric bring-up sequence*
  the PSP Secure World performs pre-x86. See §5.
* **Power-on of the VCN domain alone** (domain-6 work in this repo):
  necessary but not sufficient — with the firewall banks closed and no
  bridges/windows, the block is powered yet unreachable.

## 5. Why a DXE driver cannot unlock VCN

This deserves an explicit section because the natural community instinct
after the core unlock is "just write another DXE driver".

1. **Time.** The gasket is applied by the PSP Secure World *before x86
   reset*. By the time any DXE driver runs, the fabric state has already
   been programmed — or not programmed — and several of the relevant
   registers are lock-once (the DF/LockDFReg family locks after early
   setup).
2. **Reach.** The ingredients are not all reachable from x86 at DXE time:
   the firewall banks (`0x0900C/E000`) are Secure-World-programmed
   protection registers, and the NBIF bridge/DF window configuration is
   PSP territory. A DXE driver sees the *symptoms* (VCN MMIO reads
   hanging / returning `0xffffffff`), not the disease.
3. **One register vs a sequence.** The core unlock is a single SMN write
   with a clean SMU message (`0x98`) API. There is no equivalent "VCN
   enable" message — the donor BIOS shows the unlock is ~170 SMN writes
   across five group types, in phase order (clear → program → commit),
   several of which the PSP performs through its private SMN window.
4. **The empirical test already exists.** Linux runs *later* than DXE and
   with the same fabric state, and the SMU SMN write primitive from Linux
   is proven (1461/1461 writes landed in the a1v2 experiment). So
   "late writes" are possible — the runtime recipe in this package is
   exactly that test. If the runtime replay opens VCN MMIO, no DXE driver
   is needed. If it does not (e.g. because lock-once registers refuse
   runtime writes), a DXE driver — running even later, in the same locked
   environment — cannot succeed for the same reason. Either way, the DXE
   path adds nothing.
5. **The only robust fix is to make the PSP do it at boot** — i.e. patch
   the gasket the Secure World already applies. That is what the flash
   ladder does, using records taken verbatim from the working sibling.

## 6. Open questions and how the ladder isolates them

| ID | Question | Status | Isolated by |
|----|----------|--------|-------------|
| R1 | Does bank `0x0900E000` (VCN instance 1) exist on BC250 silicon? | unproven | last step only (B2c); C1/B2a/B2b never touch it. On a data abort the TOS aborts the stage — no silent skip — so a wrong guess fails loudly, and recovery is a reflash |
| R2 | Does the encrypted BL verify the gasket's RSA tail? | unknown statically | all images ship with the RSA tail **zeroed** on purpose: if any ladder image boots, R2 = "not enforced" (or tolerant); the gasket edit path is then open. If none boot, signing must be addressed (different project) |
| R3 | Does the gasket group executor apply unknown/appended records? | inferred (additive container, donor-derived blocks) | C1 vs live: C1 adds only bank-12; its boot/no-boot separates "container rejected" from "record semantics" |
| R4 | 0x24 entry enumeration ambiguity | resolved by design | all images keep exactly ONE `0x24` directory entry (repointed); the original container is left orphaned |
| R5 | Will the PSP then **accept a VCN firmware image**? | known next gate from the community's attempts: VCN firmware loading is refused by the PSP today ("psp не принимает"); discovery reports a `vcn 2.0.3` placeholder for cyan_skillfish, no signed firmware exists in linux-firmware | outside this package's scope — but the fabric state programmed here is byte-for-byte what the working donor has when its PSP loads VCN firmware, so it is the best (and only) state to test from. Community leads: a base `2.0.0` firmware (e.g. Steam Deck's) is reported to work on 2.0.x parts |

## 7. Provenance / honesty

* Proven statically, byte-level: everything in §1–§2 (dump and donor
  parsing, group schema, cut records, policy mirror equivalence); the TOS
  facts in §3 (syscall 0x7C semantics, stage table, abort behavior); the
  lineage universality in §2 (public stock files, hash-verified against
  the community's documented hashes).
* Proven on hardware: the Linux SMN write primitive (1461/1461 writes
  landed); VCN MMIO reads hang/`0xffffffff` while the fabric is closed.
* Derived, untested on hardware: that programming ingredients 1–5
  (with policy mirrors) opens VCN MMIO. That is precisely what the two
  test paths in this package measure.
* Known additional gate beyond this package (R5): even with the fabric
  open, the driver needs VCN firmware the PSP will accept. Community
  attempts to load VCN firmware are currently refused by the PSP; no
  signed `cyan_skillfish` VCN firmware exists. Opening the fabric is the
  prerequisite for attacking that gate, and the state programmed here is
  the state the working sibling has when its PSP does load VCN firmware.
* The `26.08` community replay failure is *consistent* with the recipe
  (it tested ingredient 1 only) but is not, by itself, proof of the
  recipe.

The ladder images are built from **your own dump** (the builder refuses
unknown layouts), with all edits limited to: one free 0xFF hole, one
directory entry, the directory checksum, and — from B2a up — the 0x45
policy container. The original gasket and policy containers stay intact
on the chip for rollback comparison.
