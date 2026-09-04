# PR title

PSP Secure World VCN unlock: mechanism map, no-flash runtime recipe, and
flash-image ladder (C1/B2a/B2b/B2c)

# PR body

## Scope

- This PR adds the directory `psp-vcn-unlock/` with three deliverables: a
  complete static analysis of the VCN lock, a no-flash runtime recipe, and
  a flash-image ladder.
- `analysis/MECHANISM.md` documents the mechanism (lock location, removed
  gasket records, policy mirror, TOS syscall analysis), the argument
  against a DXE-driver approach, the verified BIOS lineage, and the open
  questions R1–R5.
- `recipe/vcn_unlock_recipe.json` defines four cumulative levels of
  ordered SMN writes (56, 119, 145, 169). `recipe/replay_vcn_unlock.py`
  applies one level per run through the proven `bc250-smu-unlock` SMN
  write primitive.
- `flash/build_ladder_images.py` builds four validated 16 MB BIOS images
  from the user's own dump and the donor. `flash/FLASHING.md` specifies
  the dump discipline, the rollback drill, the flash routes, the flash
  order, and the per-step failure-attribution tree.
- `FEEDBACK.md` is the report template; every outcome of every ladder
  step maps to a named node of the attribution tree.
- The 16 MB image binaries are excluded from the PR; every tester builds
  them from their own dump with the included builder.

## Mechanism

- The VCN lock is a fabric state, not a single register. The PSP Secure
  World programs the VCN fabric through `SEC_GASKET` (PSP directory entry
  `0x24`) as SMN writes before the first x86 instruction executes.
- The gasket container (`0x2e50` bytes at `0x982000` in all three
  verified builds) holds `(SMN address, value)` records grouped by type;
  the types relevant to VCN are `0x201`, `0x203`, `0x210`, `0x280`, and
  `0x281`.
- The BC250 gasket is the working Cezanne sibling's gasket with five VCN
  ingredients removed (next section). The `TOS_SECURITY_POLICY` container
  (PSP directory entry `0x45`) mirrors policy-listed registers and must
  agree with the gasket on those registers.
- All recovered records are taken byte-for-byte from the donor
  `A3MSTX_3.70E` and verified against the live dump (the analysis input:
  an early-build stock P5.00, sha256
  `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`).

## Removed ingredients

- Firewall bank 12 (VCN instance 0): 51 + 5 records.
- Firewall bank 0x0e (VCN instance 1): 19 + 5 records.
- Fabric configuration tail: 61 records covering the NBIF bridges and
  the DF windows.
- Segment enable: `0x210` record for SMN `0x3e810`, value 0 on BC250
  versus 6 on the donor.
- MMIO windows: the `0x32201xx` window records.

## Lineage verification

- The cut gasket is byte-identical across the publicly hosted stock
  lineage (sha256 prefix `b365d5b1…` over the `0x2e50` bytes): stock P3.00
  (`07595ca3…`), stock P5.00 (`0d6f136c…`), and the live dump
  (`b0b51651…`).
- The two P5.00 builds carry different AGESA revisions (`46.1.2.211126`,
  `46.1.2.220426`) and the same cut; the P3.00 PSP region is
  byte-identical to the live dump's.
- The policy bodies are byte-identical across the same lineage; only
  their offsets differ between builds (`0x9ca400` on the early P5.00,
  `0x9cab00` on the public P5.00).
- The builder locates the gasket, the policy container, and the free hole
  from the PSP directory itself and asserts the exact known group sizes;
  it therefore accepts the verified lineage and refuses unknown dumps.
- Verification status: exact image-hash parity on the live dump,
  completed validation on both public stocks. The recipe applies to every
  stock board and to P3.00-based mods, whose PSP region is stock.

## Why the lock is not a DXE-driver problem

- The core unlock is a single SMN register written through SMU message
  `0x98` from a DXE phase
  ([RescueMei/BC250-DXEv3-BIOSMOD](https://github.com/RescueMei/BC250-DXEv3-BIOSMOD)).
  The VCN fabric requires approximately 170 SMN writes in
  clear→program→commit phase order (firewall banks, NBIF bridges, DF
  windows, segment enable).
- The PSP Secure World performs the entire sequence before the first x86
  instruction; by DXE time the protection banks are committed and locked.
- The observed symptom (VCN MMIO reads hang, or return `0xffffffff`) is
  the closed fabric itself, not a register a driver could write.
- Linux writes SMN later than any DXE driver with the same fabric state:
  if the runtime recipe opens the VCN fabric, no driver is needed; if
  lock-once registers prevent that, a DXE driver fails for the same
  reason.
- The remaining path is the PSP itself at boot, which means restoring the
  missing gasket records. The TOS syscall-level analysis (svc `0x7C`
  executors, stage table, abort behavior) is in
  `psp-vcn-unlock/analysis/MECHANISM.md` §5.

## Runtime recipe (Path A, no flash)

- `replay_vcn_unlock.py` applies one recipe level per run, reads back
  every written register, records the match counts, and saves the results
  as JSON before any MMIO probe.
- Level `c1` (56 writes) reproduces the scope of the 26.08 community
  replay exactly; that replay did not open the VCN fabric, which makes
  `c1` the regression baseline. Levels `b2a`, `b2b`, `b2c` apply
  cumulative 119, 145, 169 writes in clear→program→commit order per bank.
- MMIO probes run in a subprocess with a timeout, because probing a
  closed fabric can hard-hang the board; results are saved before each
  probe, and a power cycle restores the factory state.
- The script snapshots and restores the SMU registers the unlock
  primitive touches (`0x7B38`, `0x19780–8C`, `0x17E1C`).

## Flash-image ladder (Path B, persistent)

- `build_ladder_images.py` builds four full 16 MB images from the user's
  own dump plus the donor; each image applies one more ingredient than
  the previous.
- `testC1_probe_gasket.bin` adds bank 12 only and leaves the policy
  untouched; it isolates the gasket-edit question (R2).
- `testB2a_config_enable.bin` adds the configuration tail, the segment
  enable, and the policy mirrors; it is the first image with a policy
  change.
- `testB2b_windows.bin` adds the MMIO windows (gasket and policy); it
  isolates the window layer.
- `testB2c_bank0e_full.bin` adds bank 0x0e and completes the recipe; it
  isolates the second VCN instance.
- Every image passes in-process validation (6, 9, 11, 12 checks per image
  respectively). The edits are confined to one free hole (16-byte
  aligned, directly after the last PSP directory blob), one directory
  entry plus its checksum, and (from B2a) the `0x45` policy container;
  the original containers remain on-chip.
- The images flash through the community-standard routes (USB/EFI shell,
  flashrom, hardware programmer). `FLASHING.md` specifies the mandatory
  triple dump with hash check, the rollback drill, the flash order, the
  attribution tree, and the verification ladder.

## Open questions

- R1 (does bank `0x0900E000` exist on BC250 silicon?): unproven;
  isolated to the last step of both paths (image B2c, recipe level
  `b2c`). A data abort during TOS stage application fails loudly;
  recovery is a reflash (flash path) or a power cycle (runtime path).
- R2 (does the encrypted PSP bootloader verify the gasket's RSA tail?):
  answered "enforced" on P3.00 by the community field report below: a
  single-bit flip of the gasket RSA signature alone prevents boot. Every
  ladder image ships with the RSA tail zeroed, so on P3.00-class boards
  the images are expected to be rejected before the VCN records are
  applied; a booting image on any other lineage still answers R2 as "not
  enforced or tolerant" for that lineage.
- R3 (does the gasket group executor apply appended records?): inferred
  from the additive container format. C1's boot or no-boot separates
  container rejection from record semantics.
- R4 (0x24 directory-entry enumeration ambiguity): resolved by design;
  every image keeps exactly one `0x24` entry (repointed), and the
  original container is left orphaned.
- R5 (will VCN firmware load and execute once the fabric is open?): the
  repository documents the PSP's rejection of VCN firmware (type 13 →
  `ITEM_NOT_FOUND`, `0xffff0008`) and the direct-load workaround, which
  places firmware without proving execution; no signed `cyan_skillfish`
  VCN firmware exists, and a base 2.0.0 image is the candidate. This gate
  follows the fabric gate, lies outside this PR's scope, and is documented
  in `MECHANISM.md` as the next step.

## P3.00 field report (community, 2026-09-02/03)

Reported by Artem (BC-250, BIOS P3.00, PMFW 88.6.0, MeiMeiDXE v2.1).

- Path A, level `c1`: the first write fails — `WRITE FAIL [0] group
  0x201 0x0900c234 <- 0x00000000`, `queue 3 msg 0x2C timed out - SMU
  wedged`, `ok_writes: 0`. The unlock itself works on that board (gate
  `0xFD` → unlocked, SMU alive), so the failure is specific to the
  closed bank-12 range.
- Address-width hypothesis tested and retracted by the reporter:
  `smn_read32(0x0115A870)` returns normally, so the mem64 primitive
  (Q3 `0x2A/0x2B/0x2C`) carries the full 32-bit SMN address;
  `0x0105A870`/`0x0905A870` time out. The wedge is region-specific
  (fabric not answering), not an address-width limit.
- Closed `0x0900Cxxx` was unreachable through every host-side transport
  tested on that board: mem64 Q3 (`0x2A/0x2C`) → SMU timeout/wedge;
  fw-window (`0x28/0x29`) → no working access; raw config `0xB8/0xBC` →
  hard hang of the whole machine.
- Path B: `testC1_probe_gasket.bin` built clean (builder 6/6 PASS, donor
  SHA accepted, flashrom VERIFIED) but the board did not boot; rollback
  through an external programmer (Pico 2 serprog) restored the original
  image and the board booted again.
- Minimal R2 test on the same board: exactly one bit of the first byte
  of the gasket RSA signature flipped (`0x984d50: 0x14 → 0x15`), nothing
  else changed (container size, signed body, `sha256(body)`, PSP
  directory/Fletcher32, policy `0x45` all identical). Flash VERIFIED;
  the board did not boot; the untouched image boots after restore.
  Conclusion (reporter's, high confidence): on P3.00 the PSP verifies
  the gasket RSA signature before accepting the container, so
  zeroed-tail ladder images are filtered before the VCN records are
  applied.
- Discrepancy, unresolved: the 26.08 replay on the author's board
  accepted all 56 bank-12 writes (first write `0x0900c234` included,
  control-run readback `0x0900c234` `0x0 → 0x1`); on this P3.00 board
  the same first write wedges the SMU. Candidate variables: SMU-unlock
  completeness, BIOS mod state, PMFW version, library version.

## Requested tests, in this order

- Path A (approximately 10 minutes, no flash): run
  `recipe/replay_vcn_unlock.py` per level (`c1` → `b2a` → `b2b` → `b2c`,
  power cycle between runs) and attach the JSON results. Any VCN MMIO
  value other than `0xffffffff`, or any read that does not hang, is a
  positive result.
- Path B (flash route): follow `flash/FLASHING.md` exactly, starting with
  the triple dump and the rollback drill, and flash
  `testC1_probe_gasket.bin` first.
- C1 boots ⇒ R2 is "not enforced" on that board and the remaining ladder
  is unblocked. C1 does not boot ⇒ consistent with the P3.00 field
  report (R2 enforced there); the flash path is closed on that lineage
  until signing is solved. Either outcome is informative — the field
  report covers P3.00 only.
- Reports go through `FEEDBACK.md`; negative results carry the same value
  as positive ones.

## Correspondence with the repository's findings

- The repository's README establishes: VCN 2.0.3 is present with harvest
  0; the VCN power domain (domain 6) is switched on through
  `FUN_00023b14(6, 1)`; a second gate (clock, reset, isolation) holds the
  block down; the PSP rejects VCN firmware (type 13 → `ITEM_NOT_FOUND`);
  VCN MMIO access hangs the board.
- The mechanism documented here identifies the second gate as an SMN
  fabric state: the programming the PSP Secure World performs through
  `SEC_GASKET` before the first x86 instruction. On BC250 the five VCN
  ingredient record groups are removed from the gasket, so that
  programming never runs.
- The recovered record list is the SMN-level candidate answer to the
  README's open thread 1 (name the exact gate still asserted): the
  missing programming consists of firewall bank 12, firewall bank 0x0e,
  the configuration tail, the segment enable, and the MMIO windows.
- This PR supplies the component absent from the repository's findings:
  the exact register list of the missing programming, recovered from the
  working Cezanne sibling, plus the two test paths (runtime recipe,
  flash-image ladder).

## Safety properties

- The builder requires the user's own dump, auto-detects the layout,
  asserts the exact known cut gasket, validates every image, and confines
  all edits as specified above; no image is built from a third party's
  dump.
- Runtime replay is reversible by power cycle. MMIO probes are
  subprocess-isolated with a timeout, and results are saved before each
  probe.
- Openly untested by the author: R1 and the end-to-end claim itself;
  R2 is answered for P3.00 by the community field report (enforced
  there). Every static statement is hash-verifiable from the public
  source images.

## Sources

- Live dump: an early-build stock P5.00 ("Robin 5.0", AGESA
  `46.1.2.211126`), sha256
  `b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608`,
  triple-dumped and hash-matched.
- Lineage verification: the community's public stock files with their
  documented hashes (P3.00 `07595ca3…`, P5.00 `0d6f136c…`), from
  https://elektricm.github.io/amd-bc250-docs/bios/flashing/.
- Donor: Cezanne `A3MSTX_3.70E`, sha256 `bf41928820c7e7c8…`.
- Runtime primitives: `bc250-smu-unlock` (SMU Q3 `0x2B/0x2C` mem64 SMN
  write path; verified 2026-08-26: 56/56 bank-12 writes accepted with
  the SMU alive per write, control-run readback `0x0900c234` `0x0 →
  0x1`; the full 1461-write replay has not been run) and
  `daveconde/bc250-vcn-enable` (MMIO probe helpers).

## Пояснение на русском

- Этот PR добавляет каталог `psp-vcn-unlock/`: анализ механизма блокировки
  VCN, runtime-рецепт без прошивки и лестницу образов для прошивки.
- Механизм: VCN на BC250 выключен не AGESA и не DXE-модулем. Пять
  VCN-ингредиентов вырезаны из гаскета `SEC_GASKET` (запись `0x24` каталога
  PSP) — программы, которую PSP Secure World применяет к фабрике SoC до
  первой инструкции x86.
- Записи восстановлены побайтово из донора `A3MSTX_3.70E` (рабочий сиблинг
  Cezanne) и сверены с живым дампом BC250.
- Ингредиенты: банк файрвола 12 (инстанс VCN 0, 51+5 записей), банк
  `0x0e` (инстанс 1, 19+5), хвост конфигурации фабрики (61 запись: мосты
  NBIF, окна Data Fabric), включение сегмента VCN (`0x3e810`: 0 → 6),
  широкие окна MMIO `0x32201xx`; плюс зеркала в контейнере политики
  `TOS_SECURITY_POLICY` (`0x45`) для регистров из списка политики.
- Вырезанный гаскет побайтово идентичен во всей публичной стоковой линейке
  (P3.00 `07595ca3…`, публичный P5.00 `0d6f136c…`, ранний P5.00
  `b0b51651…`; две ревизии AGESA). Рецепт применим к каждой стоковой
  плате; скрипт сборки находит layout по каталогу PSP и отвергает
  неизвестные дампы.
- Почему не DXE-драйвер: разблокировка ядер — один регистр SMN через
  сообщение SMU `0x98`; VCN — последовательность приведения фабрики
  (~170 записей SMN в порядке clear→program→commit), которую PSP Secure
  World выполняет до старта x86. К моменту DXE банки файрвола закоммичены
  и залочены.
- Путь A (без прошивки, ~10 минут, обратим циклом питания):
  `recipe/replay_vcn_unlock.py` применяет уровень рецепта через
  примитив записи SMN из `bc250-smu-unlock`. Уровень `c1` (56 записей) в
  точности повторяет реплей сообщества от 26.08 и является базовой линией
  регрессии; уровни `b2a`/`b2b`/`b2c` — 119/145/169 кумулятивных записей.
- Путь B (прошивка): четыре полных образа 16 МБ собираются из вашего
  дампа и донора (`flash/build_ladder_images.py`). C1 — проба подписи R2
  (RSA-хвост обнулён); B2a добавляет хвост конфигурации, включение
  сегмента и зеркала политики; B2b добавляет окна; B2c добавляет банк
  `0x0e` (полный рецепт). Прошивка — стандартными маршрутами сообщества
  (USB/EFI shell, `flashrom`, программатор); протокол — в
  `flash/FLASHING.md`.
- Полевой отчёт P3.00 (Artem, 02–03.09): первая запись c1
  (`0x0900c234`) вешает SMU на его плате; mem64-примитив передаёт полный
  32-битный SMN-адрес (клин региональный, не разрядность — проверено
  чтением `0x0115A870`); закрытый `0x0900Cxxx` недоступен через все
  проверенные host-транспорты (mem64 Q3 — таймаут SMU, fw-window
  `0x28/0x29` — нет доступа, raw config `0xB8/0xBC` — полный завис
  машины). Path B: C1 не грузится; однобитный флип RSA-подписи гаскета
  (`0x984d50: 0x14→0x15`, больше ничего не менялось) — плата не
  грузится, оригинал после отката грузится ⇒ на P3.00 RSA-подпись
  гаскета проверяется до применения контейнера (R2 = «enforced» для
  P3.00). Расхождение с платой автора (26.08: все 56 записей приняты) —
  предмет разбирательства.
- Что просим у сообщества: прогнать путь A по уровням (цикл питания между
  уровнями) и приложить JSON-результаты; либо путь B по протоколу,
  начиная с C1. Отчёт — по шаблону `FEEDBACK.md`; отрицательные
  результаты равноценны положительным: каждое завершение сворачивает
  часть дерева атрибуции.
- Открытые вопросы: R2 — проверяет ли зашифрованный загрузчик PSP
  RSA-хвост гаскета (отвечает образ C1); R1 — существует ли банк `0x0e`
  на кремнии BC250 (изолирован в B2c); R5 — примет ли PSP прошивку VCN
  после открытия фабрики (вне рамок PR, задокументирован как следующий
  шаг).
- Документы: `analysis/MECHANISM.md` (механизм, TOS-анализ, линейка,
  R1–R5), `flash/FLASHING.md` (дисциплина дампов, тренировка отката,
  маршруты прошивки, дерево атрибуции), `FEEDBACK.md` (шаблон отчёта).

## Call for testers / Ищем тестеров

- Есть CH347/CH341A? Прогоните лестницу по `flash/FLASH-STEP-BY-STEP.md`
  (дамп ×3 → откат-дрель → C1 → дерево решений). Потерять плату нельзя:
  на каждом шаге возвращается ваш собственный дамп.
- Ищем дампы 16 МБ: другие версии BIOS BC-250, retail Cezanne, и любой
  BC-250 с уже работающим VCN — такой дамп закроет оставшиеся вопросы.
