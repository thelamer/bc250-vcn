# The BC250 VCN lock: complete mechanism

## Inputs and method

- This document explains, at the register level, why the BC250 (Cyan
  Skillfish) ships with its VCN (video core) disabled, what exactly is
  missing compared to a working Cezanne sibling BIOS, and how the unlock
  recipe was derived.
- Every statement is backed by byte-level analysis of two images: the
  live BC250 SPI dump ("Robin 5.0", sha256
  `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`)
  and a donor BIOS from the working sibling board family (Cezanne
  `A3MSTX_3.70E`, sha256 `bf419288…`).

## 1. Where the lock lives

- The BC250's x86 cores do not gate the VCN. The gate is applied by the
  AMD PSP Secure World before the first x86 instruction runs:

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

- The `SEC_GASKET` (directory entry `0x24`) is a container of groups:

```
$PS1 container:  0x100 header (sizes, sha256(body) @ +0xd0, RSA tail)
                 body: 0x40-byte table header, then groups:
                 { u32 type; u32 count; (u32 smn_addr; u32 value) × count }
```

- Each record is one 32-bit write into the SMN (System Management Network)
  address space, the space that holds Northbridge/DF/SMU configuration on
  AMD platforms.
- The Secure World walks the groups at boot and programs the SoC fabric:
  firewall banks, Data Fabric windows, NBIF (PCIe/NBIF root complex)
  bridges, segment enables, MMIO windows.
- The live BC250 gasket contains five groups: `0x201` (1230 records),
  `0x203` (31), `0x210` (13), `0x280` (100), `0x281` (31).
- The donor BIOS carries the same group system with the VCN records
  present. The BC250 gasket is the donor gasket with every VCN-relevant
  record cut out; no other structural difference was found.

### The cut is universal across the whole stock lineage

- The community's publicly hosted stock builds were compared
  byte-for-byte. All three carry the byte-identical cut gasket (sha256
  `b365d5b1…` over the `0x2e50`-byte container at `0x982000`) and
  byte-identical policy bodies.
- Stock P3.00 (sha256
  `07595ca3aecf8a4caa28a397b5298f3946a1b769f87b16f67adc369c3f69045c`):
  the PSP region is byte-identical to the live dump's.
- Stock P5.00 late (sha256
  `0d6f136cb120cf3b2de26d5c4d7f255604fdbf4b9442af5ba55419b95b89aa82`,
  AGESA `46.1.2.220426`): the policy container is shifted to `0x9cab00`
  and the free hole to `0x9dc940`.
- Live P5.00 early (sha256
  `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`,
  AGESA `46.1.2.211126`): the board analyzed here.
- P3.00-based community mods (CHIPSETMENU, MeiMeiDXE) touch only the
  DXE/NVRAM regions; their PSP region is stock, so the same gasket is
  present.
- Every stock BC250 board therefore ships the same VCN cut, and the
  recipe below applies to the whole stock lineage.
- The builder locates the gasket, the policy container, and the free hole
  from the PSP directory itself and refuses unknown layouts.

## 2. What was cut: the five ingredients

- Ingredient 1, firewall bank `0x0900C000-0x0900CFFF` (bank 12, VCN
  instance 0), groups `0x201` + phase records in `0x280`: opens the
  protection windows around the VCN0 SMN block. The unlock sequence is:
  phase register `0x234` clear → program (`0x910`, `0x914`, `0x930`,
  `0xb80`, plus 46 more) → commit (`0x234=1`). BC250: absent. Donor:
  51 + 5 records.
- Ingredient 2, firewall bank `0x0900E000-0x0900EFFF` (bank `0x0e`, VCN
  instance 1), groups `0x201` + `0x280`: the same function for the second
  VCN instance. BC250: absent. Donor: 19 + 5 records.
- Ingredient 3, fabric configuration tail (61 records), group `0x280`:
  NBIF bridge enables `0x01c760-0x01c78c`, Data-Fabric MMIO windows
  (`0x3a2011c=0x107ff`, `0x3a20124=0x10fff`), tops
  (`0x3a20120`/`0x3a20128=0xffff0000`), mirror `0x3d201xx`, zero table.
  BC250: 2 records only (`0x3a2011c=0x87ff`, `0x3a20120=0xffff0000`),
  so the VCN windows are closed. Donor: the full 61-record tail.
- Ingredient 4, VCN segment enable, group `0x210`: `0x3e810`: 0 → 6
  (VCN_SEG enable), `0x1f8a4=0xb`, `0x1f820=0x185103`. BC250:
  `0x3e810 = 0`, the VCN segment disabled. Donor: enabled.
- Ingredient 5, wide MMIO windows `0x32201xx`, groups `0x203` + `0x281`:
  window base/mask pairs; e.g. `0x322011c`: `0x80ff` → `0x103ff`, tops
  `0x3220120`/`28`/`30`/`38=0xffff0000`. BC250: narrow windows. Donor:
  the donor window set.
- A sixth element is not a gasket edit but a consistency requirement: the
  `TOS_SECURITY_POLICY` (entry `0x45`). Its body is a group table in the
  same schema (group count word at `+0`, groups from `+0x40`), and it
  mirrors the expected applied state; for the live dump it is
  byte-identical to the gasket for groups `0x210`/`0x280`/`0x281`.
- Bank-12 and bank-`0x0e` registers are not policy-listed, so ingredient 1
  alone needs no policy change. Ingredients 3 and 4 touch policy-listed
  registers (`0x3a2011c`, `0x3e810`), and ingredient 5 touches the `0x281`
  window list, so the policy body is patched in place to match (values
  only; the container size is unchanged, so the directory is not
  touched).

## 3. Who executes the gasket (TOS analysis)

- Reversing the extracted TrustOS body (Thumb-2, the unencrypted part of
  the PSP firmware) established the execution model:
- TOS syscall `0x7C` (case `0x4D28`) is an SMN write primitive: `r0` =
  SMN address, `r1` = value, `r2` = width (byte/half/word). It writes
  through a 1 MB window port (`0x2FCC` → virtual `0x01000000 | port<<20`)
  with an allow-list filter (SMN < `0x03700000`,
  `[0x03800000,0x03900000)`, ≥ `0x03A00000`). An out-of-range write
  causes a data abort; there is no silent skip.
- The `DRIVER_ENTRIES` stage table walks the stages `0x211 → 0x214 →
  0x215 → 0x221 → 0x222 → 0x284` in code order, and the first failed
  write aborts the stage.
- The executor that walks the gasket groups `0x201`/`0x280`/`0x281` is in
  the encrypted bootloader, outside every file currently decryptable.
  This is the one part of the chain that remains inferred from behavior
  rather than read from code.
- No signature verification exists inside the TOS body; the only generic
  `$PS1` blob loader found checks sizes only. Whether the encrypted
  bootloader enforces the gasket's RSA tail before applying it is unknown
  from static analysis. This is open question R2 (see §6) and the reason
  the flash ladder starts with a signature probe (C1).

## 4. Why earlier attempts failed

- The 56-record runtime replay (community, 2026-08-26) replayed only
  ingredient 1 (bank 12, 51 + 5 records). All writes landed, but VCN MMIO
  stayed dead, exactly what the recipe predicts: without the fabric
  configuration tail (ingredient 3), the segment enable (ingredient 4),
  and the windows (ingredient 5), the bridges to the VCN block are never
  opened. The `c1` level of the runtime recipe reproduces this test
  exactly as the regression baseline.
- The "second gate" after the core unlock: the core unlock (RescueMei
  DXEv3 style) is a single SMN register write delivered via SMU message
  `0x98` from a DXE driver, and it works because a core enable is one
  leaf register. VCN is not one register; it is a fabric bring-up
  sequence the PSP Secure World performs pre-x86 (see §5).
- The power-on of the VCN domain alone (the domain-6 work in this repo)
  is necessary but not sufficient: with the firewall banks closed and no
  bridges/windows, the block is powered yet unreachable.

## 5. Why a DXE driver cannot unlock VCN

- Time: the gasket is applied by the PSP Secure World before x86 reset.
  By the time any DXE driver runs, the fabric state has already been
  programmed, or not programmed, and several of the relevant registers
  are lock-once (the DF/LockDFReg family locks after early setup).
- Reach: the ingredients are not all reachable from x86 at DXE time. The
  firewall banks (`0x0900C/E000`) are Secure-World-programmed protection
  registers, and the NBIF bridge/DF window configuration is PSP
  territory. A DXE driver observes the effects (VCN MMIO reads hanging,
  or returning `0xffffffff`), not the cause.
- One register versus a sequence: the core unlock is a single SMN write
  with a clean SMU message (`0x98`) API. No equivalent "VCN enable"
  message exists; the donor BIOS shows the unlock is ~170 SMN writes
  across five group types, in phase order (clear → program → commit),
  several of which the PSP performs through its private SMN window.
- The runtime write primitive from Linux is proven to REACH the SMU
  (mailbox accepted), but writes into a CLOSED fabric bank are not proven
  to land: the earlier a1v2 1461-write experiment never completed (its run
  log ends at the unlock stage), and on 2026-09-02 a community tester on
  stock P3.00 observed the very first bank-12 write of level c1 wedge the
  SMU mailbox (Q3 0x2C timeout). The only completed runtime replay is the
  2026-08-26 56-write bank-12 attempt over the fire-and-forget Q3 0x98
  primitive: writes were accepted but produced no observable state change
  (control register 0x1 -> 0x1, VCN MMIO stayed all-ones). The runtime
  recipe in this package is therefore a falsification test of the
  closed-fabric model, not a proven unlock path.
- If the runtime replay opens VCN MMIO, no DXE driver is needed. If it
  does not (e.g. because lock-once registers refuse runtime writes), a
  DXE driver, running even later in the same locked environment, cannot
  succeed for the same reason. In both cases the DXE route produces no
  additional capability.
- The only robust fix is to make the PSP program the fabric at boot:
  patching the gasket the Secure World already applies. That is what the
  flash ladder does, using records taken verbatim from the working
  sibling.

## 6. Open questions and how the ladder isolates them

- R1 (does bank `0x0900E000` (VCN instance 1) exist on BC250 silicon?):
  status unproven; isolated to the last step only (B2c), which C1/B2a/B2b
  never touch. On a data abort the TOS aborts the stage (no silent skip),
  so a wrong guess fails visibly, and recovery is a reflash.
- R2 (does the encrypted BL verify the gasket's RSA tail?):
  **ANSWERED 2026-09-03 — STRICT.** Field experiment on stock P3.00
  (PMFW 88.6.0): flipping a single bit of the gasket RSA tail (offset
  0x984d50) in an otherwise byte-identical working image prevents boot;
  restoring the byte restores boot immediately. Therefore all
  zeroed-signature ladder images are rejected by the PSP before any VCN
  record applies. The ladder remains as the exact recipe and will become
  flashable only when a correctly signed container is available. The
  `$PS1` blob loader in TOS checks sizes only — the enforcement lives in
  the encrypted bootloader, consistent with this result.
- R3 (does the gasket group executor apply unknown/appended records?):
  status inferred (additive container, donor-derived blocks); isolated
  by C1 versus the live dump, because C1 adds only bank 12 and its
  boot/no-boot separates container rejection from record semantics.
- R4 (0x24 directory-entry enumeration ambiguity): status resolved by
  design; all images keep exactly one `0x24` directory entry (repointed),
  and the original container is left orphaned.
- R5 (will the PSP then accept a VCN firmware image?): status known next
  gate from the community's attempts: VCN firmware loading is refused by
  the PSP today ("psp не принимает"), discovery reports a `vcn 2.0.3`
  placeholder for cyan_skillfish, and no signed firmware exists in
  linux-firmware. Isolation: outside this package's scope, but the fabric
  state programmed here is byte-for-byte what the working donor has when
  its PSP loads VCN firmware, so it is the best (and only) state to test
  from. Community lead: a base `2.0.0` firmware (e.g. the Steam Deck's)
  is reported to work on 2.0.x parts.

## 7. Provenance and honesty

- Proven statically, byte-level: everything in §1–§2 (dump and donor
  parsing, group schema, cut records, policy mirror equivalence); the TOS
  facts in §3 (syscall `0x7C` semantics, stage table, abort behavior); the
  lineage universality in §1 (public stock files, hash-verified against
  the community's documented hashes).
- Proven on hardware: VCN MMIO reads hang/return `0xffffffff` while the
  VCN fabric is closed; host-side SMN access to the closed bank-12 is
  unavailable through every tested path (mem64 Q3 0x2A/0x2C -> SMU
  timeout after the first closed-bank write; fw-window 0x28/0x29 -> no
  access; raw config 0xB8/0xBC -> hard hang; fire-and-forget Q3 0x98 ->
  writes accepted but silently dropped). NOT proven: a completed
  full-gasket runtime replay (the a1v2 1461-write run never finished).
- Derived, untested on hardware: that programming ingredients 1–5 (with
  the policy mirrors) opens VCN MMIO. That is precisely what the two test
  paths in this package measure.
- Known additional gate beyond this package (R5): even with the fabric
  open, the driver needs VCN firmware the PSP will accept. Community
  attempts to load VCN firmware are currently refused by the PSP, and no
  signed `cyan_skillfish` VCN firmware exists. Opening the fabric is the
  prerequisite for attacking that gate, and the state programmed here is
  the state the working sibling has when its PSP does load VCN firmware.
- The 26.08 community replay failure is consistent with the recipe (it
  tested ingredient 1 only) but is not, by itself, proof of the recipe.
- The ladder images are built from your own dump; the builder refuses
  unknown layouts.
- All edits are limited to: one free `0xFF` hole, one directory entry, the
  directory checksum, and (from B2a up) the `0x45` policy container. The
  original gasket and policy containers stay intact on the chip for
  rollback comparison.
