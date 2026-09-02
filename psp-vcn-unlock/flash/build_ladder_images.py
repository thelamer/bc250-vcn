#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BC250 (Cyan Skillfish) VCN unlock - image-ladder builder + validator + recipe
emitter.

Builds four test BIOS images from YOUR OWN dump of the BC250 SPI flash plus
a donor BIOS from the working Cezanne sibling (A3MSTX_3.70E). The ladder tests
the complete VCN unlock recipe derived from the donor, one ingredient per
step, with clean failure attribution.

Ladder:
  C1  testC1_probe_gasket.bin        bank-12 only (pure signature probe)
  B2a testB2a_config_enable.bin      + NBIF bridges / DF windows / VCN_SEG
                                    enable + TOS_SECURITY_POLICY mirrors
  B2b testB2b_windows.bin            + wide 0x32201xx windows (gasket+policy)
  B2c testB2c_bank0e_full.bin        + bank-0e (second VCN instance, full recipe)

Mechanism summary (see ../analysis/MECHANISM.md):
The PSP Secure World applies the SEC_GASKET (PSP directory entry 0x24) at
boot: a container of groups {type, count, (smn_address, value)[]}. On the
BC250 dump the VCN-relevant records are cut out: firewall bank 12 (VCN
instance 0), bank 0x0e (VCN instance 1), the fabric config tail of group
0x280 (NBIF bridges + DF windows), the 0x210 VCN_SEG enable (0x3e810 stays
0 = disabled) and the wide window bank 0x32201xx. The donor BIOS carries all
of them. The builder merges the donor records into the dump's gasket and
repoints the single 0x24 directory entry to the merged container placed in a
free 0xFF hole; the directory checksum (fletcher32) is recomputed; the new
container's RSA tail is zeroed on purpose - flashing the ladder first tests
whether the boot chain enforces the gasket signature at all (open question,
the verifier lives in the encrypted PSP bootloader).

The TOS_SECURITY_POLICY (entry 0x45) is a second group table that mirrors the
expected applied state. Bank-12/bank-0e registers are not policy-listed on
the BC250 dump, so C1 leaves the policy untouched; B2a+ mirror the two listed
registers that the recipe changes (0x3a2011c, 0x3e810) in place.

Usage:
  python build_ladder_images.py --live spi.bin --cezanne A3MSTX_3.70E \
      [--out images] [--emit-recipe vcn_unlock_recipe.json]

All four images are validated in-process; the script aborts on any failed
assert. Everything outside (hole, 0x24 entry, directory checksum, 0x45
container for B2a+) stays byte-identical to your dump.

Requires Python 3.8+; no third-party dependencies.
"""
import argparse
import hashlib
import json
import os
import struct

# ---------------------------------------------------------------------------
# Layout. The $PSP directory sits at 0x8e0000 with 19 entries on every
# verified build. The gasket (0x24) and policy (0x45) blobs and the free
# hole are LOCATED FROM THE DIRECTORY ITSELF, because blob placement
# shifts slightly between stock builds. Verified builds (the cut gasket is
# byte-identical across all three - sha256 b365d5b1... over 0x2e50 bytes):
#   stock P3.00          07595ca3aecf8a4caa28a397b5298f3946a1b769f87b16f67adc369c3f69045c
#   stock P5.00 (late)   0d6f136cb120cf3b2de26d5c4d7f255604fdbf4b9442af5ba55419b95b89aa82
#   live P5.00 (early)   b0b51651f2ff09537be5ff3ce8b1baa658f0656c1351a6c8001b31bd7b160608
# P3.00-based mods (e.g. CHIPSETMENU, MeiMeiDXE) keep the PSP region
# untouched and work too. Anything else is refused loudly.
# ---------------------------------------------------------------------------
DIR_OFF = 0x8e0000           # $PSP directory (asserted below)
DIR_COUNT = 19
POLICY_BODY_LEN = 0x4e0

# Donor (Cezanne A3MSTX_3.70E) geometry
CEZ_GASKET_OFF = 0x25a000     # region-A primary gasket (sub=0x00)
CEZ_POLICY_OFF = 0x2d7000     # region-A 0x45 policy sub=0x00 (body 0x17f0)
CEZ_POLICY_BODY_LEN = 0x17f0

B12_LO, B12_HI = 0x0900C000, 0x0900CFFF   # VCN instance 0 firewall bank
B0E_LO, B0E_HI = 0x0900E000, 0x0900EFFF   # VCN instance 1 firewall bank

# the cut gasket's exact group sizes - identical across the verified lineage
EXPECT_GROUPS = {0x201: 1230, 0x203: 31, 0x210: 13, 0x280: 100, 0x281: 31}

GROUP_ORDER = (0x201, 0x203, 0x210, 0x280, 0x281)


def detect_layout(live):
    """Find gasket/policy blobs and the free hole from the $PSP directory.

    The hole starts right after the last PSP blob (in practice the 0x51
    container end): free padding up to the DXE region. Works for every
    verified stock build without a per-build table."""
    magic, cks, count, info = struct.unpack(
        '<4sIII', bytes(live[DIR_OFF:DIR_OFF + 0x10]))
    assert magic == b'$PSP' and count == DIR_COUNT, \
        'unsupported dump: $PSP header mismatch (expected the BC250 ' \
        'layout: magic $PSP, 19 entries, at 0x8e0000)'
    entries = []
    for i in range(count):
        e = bytes(live[DIR_OFF + 0x10 + i * 0x10:
                       DIR_OFF + 0x20 + i * 0x10])
        entries.append((e[0], e[1],
                        struct.unpack('<I', e[4:8])[0],
                        struct.unpack('<I', e[8:12])[0]))
    g_idx = [i for i, e in enumerate(entries) if e[0] == 0x24]
    p_idx = [i for i, e in enumerate(entries) if e[0] == 0x45]
    assert len(g_idx) == 1 and len(p_idx) == 1, \
        'unsupported dump: need exactly one 0x24 and one 0x45 entry'
    g, p = entries[g_idx[0]], entries[p_idx[0]]
    assert g[2] == 0x2e50, 'unexpected gasket size %#x' % g[2]
    assert p[2] == 0x100 + POLICY_BODY_LEN + 0x100, \
        'unexpected policy size %#x' % p[2]
    hole = max(((e[3] & 0xFFFFFF) + e[2]) for e in entries)
    hole = (hole + 0xF) & ~0xF
    assert all(b == 0xFF for b in live[hole:hole + 0x4000]), \
        'no free hole after the last PSP blob - dump layout unsupported'
    return {'gasket_idx': g_idx[0], 'gasket_off': g[3] & 0xFFFFFF,
            'policy_idx': p_idx[0], 'policy_off': p[3] & 0xFFFFFF,
            'new_off': hole, 'hole_size': 0x4000}


def fletcher32(data: bytes) -> bytes:
    c0 = c1 = 0xFFFF
    for i in range(0, len(data) - 1, 2):
        w = struct.unpack('<H', data[i:i + 2])[0]
        c0 += w
        c1 += c0
        if (i // 2) % 360 == 0:
            c0 = (c0 & 0xFFFF) + (c0 >> 16)
            c1 = (c1 & 0xFFFF) + (c1 >> 16)
    for _ in range(2):
        c0 = (c0 & 0xFFFF) + (c0 >> 16)
        c1 = (c1 & 0xFFFF) + (c1 >> 16)
    return struct.pack('<I', (c1 << 16) | c0)


def parse_groups(data, off):
    """SEC_GASKET container at `off`: 0x100 header, 0x40-byte body header,
    groups {u32 type; u32 count; (u32 smn_addr; u32 value) x count}."""
    ss = struct.unpack('<I', data[off + 0x14:off + 0x18])[0]
    body = data[off + 0x100:off + 0x100 + ss]
    pos, groups = 0x40, []
    while pos + 8 <= len(body):
        t, cnt = struct.unpack('<II', body[pos:pos + 8])
        assert pos + 8 + cnt * 8 <= len(body), f'group overrun at {pos:#x}'
        pos += 8
        recs = [struct.unpack('<II', body[pos + i * 8:pos + i * 8 + 8])
                for i in range(cnt)]
        pos += cnt * 8
        groups.append((t, recs))
    return ss, groups


def parse_policy_groups(data, body_off, body_len):
    """TOS_SECURITY_POLICY body: u32 group count at +0 (doubles as format
    word), groups from +0x40 in the same schema as the gasket."""
    body = data[body_off:body_off + body_len]
    count = struct.unpack('<I', body[:4])[0]
    pos, groups = 0x40, []
    for _ in range(count):
        t, cnt = struct.unpack('<II', body[pos:pos + 8])
        assert pos + 8 + cnt * 8 <= len(body), f'policy group overrun {pos:#x}'
        recs = [struct.unpack('<II', body[pos + 8 + i * 8:
                                       pos + 16 + i * 8])
                for i in range(cnt)]
        groups.append((t, recs))
        pos += 8 + cnt * 8
    assert pos == len(body), (hex(pos), hex(len(body)))
    return groups


def build_container(header_src, body_hdr, groups, sig=b'\x00' * 0x100):
    body = body_hdr
    for t, recs in groups:
        body += struct.pack('<II', t, len(recs))
        for a, v in recs:
            body += struct.pack('<II', a, v)
    hdr = bytearray(header_src)
    hdr[0x14:0x18] = struct.pack('<I', len(body))            # size_signed
    hdr[0x50:0x54] = struct.pack('<I', len(body))            # size_uncompressed
    hdr[0x6c:0x70] = struct.pack('<I', 0x100 + len(body) + 0x100)  # rom_size
    hdr[0xd0:0xf0] = hashlib.sha256(body).digest()           # sha256(body)
    return bytes(hdr) + body + sig


def set_dir_entry(d, idx, typ, size, offset):
    e = bytearray(0x10)
    e[0] = typ
    e[1] = 0                      # subprogram
    e[2:4] = struct.pack('<H', 0)  # flags
    e[4:8] = struct.pack('<I', size)
    e[8:12] = struct.pack('<I', offset)
    e[12:16] = struct.pack('<I', 0)  # reserved
    d[DIR_OFF + 0x10 + idx * 0x10:DIR_OFF + 0x10 + (idx + 1) * 0x10] = e


def update_dir_checksum(d, count):
    d[DIR_OFF + 8:DIR_OFF + 12] = struct.pack('<I', count)
    end = DIR_OFF + 0x10 + count * 0x10
    d[DIR_OFF + 4:DIR_OFF + 8] = fletcher32(d[DIR_OFF + 8:end])


def bank(recs, lo, hi):
    return [(a, v) for a, v in recs if lo <= a <= hi]


def addr_map(recs):
    m = {}
    for a, v in recs:
        m.setdefault(a, v)
    return m


def port_window_bank(robin_recs, czmap):
    """Substitute donor values on shared addresses, append donor-only
    addresses, keep BC250-only addresses untouched."""
    out, seen = [], set()
    for a, v in robin_recs:
        if a in czmap:
            out.append((a, czmap[a]))
            seen.add(a)
        else:
            out.append((a, v))
    for a, v in czmap.items():
        if a not in seen:
            out.append((a, v))
    return out


def build_ladders(live, cez):
    """live: bytearray(16MB SPI dump); cez: bytes(donor image).
    Returns dict with the four merged gaskets and everything the image
    writer / policy patcher / recipe emitter needs."""
    # ---- sanity of the live dump -------------------------------------------
    layout = detect_layout(live)
    pol_off = layout['policy_off']
    g = bytes(live[layout['gasket_off']:layout['gasket_off'] + 0x2e50])
    robin_hdr = g[:0x100]
    robin_bh = g[0x100:0x140]
    _, rgroups = parse_groups(g, 0)
    rgroups = dict(rgroups)
    assert {t: len(r) for t, r in rgroups.items()} == EXPECT_GROUPS, \
        'unexpected gasket content: the group sizes do not match the ' \
        'known (cut) BC250 gasket - unsupported dump'
    assert tuple(sorted(rgroups)) == GROUP_ORDER, \
        f'unexpected gasket groups: {sorted(rgroups)}'

    pol_groups = parse_policy_groups(bytes(live), pol_off + 0x100,
                                      POLICY_BODY_LEN)
    pol_types = [t for t, _ in pol_groups]
    assert pol_types == [0x210, 0x211, 0x280, 0x281], pol_types
    pol_map = dict(pol_groups)

    # ---- donor material -----------------------------------------------------
    _, cgroups = parse_groups(cez, CEZ_GASKET_OFF)
    cgroups = dict(cgroups)

    b12_201 = bank(cgroups[0x201], B12_LO, B12_HI)
    b12_280 = bank(cgroups[0x280], B12_LO, B12_HI)
    b0e_201 = bank(cgroups[0x201], B0E_LO, B0E_HI)
    b0e_280 = bank(cgroups[0x280], B0E_LO, B0E_HI)
    assert len(b12_201) == 51 and len(b12_280) == 5, \
        f'donor bank-12: {len(b12_201)}/{len(b12_280)}'
    assert len(b0e_201) == 19 and len(b0e_280) == 5, \
        f'donor bank-0e: {len(b0e_201)}/{len(b0e_280)}'

    cz280 = cgroups[0x280]
    assert cz280[243] == (0x0001F8A4, 0x0) and cz280[303] == (0x03D20128, 0xFFFF0000)
    cfg = cz280[243:304]          # 61-record fabric config tail
    # v3: donor writes NBIF 0x1c78c=0x107 in group 0x201 (record 839); no later
    # group overwrites it and the 0x45 policy does not list it. v2 ladder missed it.
    NBIF_201 = [(0x01C78C, 0x107)]
    assert len(cfg) == 61

    cz203, cz281 = addr_map(cgroups[0x203]), addr_map(cgroups[0x281])
    cz_pol_body = cez[CEZ_POLICY_OFF + 0x100:
                      CEZ_POLICY_OFF + 0x100 + CEZ_POLICY_BODY_LEN]
    assert struct.unpack('<I', cz_pol_body[:4])[0] == 14, \
        'donor policy: expected 14 groups (region-A sub=0)'
    cz_pol = parse_policy_groups(cz_pol_body, 0, CEZ_POLICY_BODY_LEN)
    cz_pol281 = addr_map(dict(cz_pol)[0x281])

    # ---- live gasket phase structure (asserted, not assumed) ----------------
    r280 = rgroups[0x280]
    assert all(v == 0 for _, v in r280[:48]) and all(
        a & 0xFFF == 0x234 for a, _ in r280[:48])
    assert r280[48] == (0x03A2011C, 0x87FF) and r280[49] == (0x03A20120, 0xFFFF0000)
    assert all(v == 1 for _, v in r280[50:])
    r210 = rgroups[0x210]
    assert r210[0] == (0x0003E810, 0x0)

    b12_clear = [b12_280[0]] + b12_280[1:4]   # 234=0 + 914/930/b80 = 0
    assert b12_clear == [(0x0900C234, 0), (0x0900C914, 0),
                         (0x0900C930, 0), (0x0900CB80, 0)]
    b12_commit = [b12_280[4]]                 # 234=1
    b0e_clear = [b0e_280[0]] + b0e_280[1:4]
    b0e_commit = [b0e_280[4]]

    # ---- the four ladders ----------------------------------------------------
    C1 = {
        0x201: rgroups[0x201] + b12_201,
        0x203: rgroups[0x203],
        0x210: rgroups[0x210],
        0x280: r280[:48] + b12_clear + r280[48:50] + r280[50:] + b12_commit,
        0x281: rgroups[0x281],
    }
    B2A = {
        0x201: rgroups[0x201] + NBIF_201 + b12_201,
        0x203: rgroups[0x203],
        0x210: [(0x0003E810, 6)] + r210[1:] + [(0x0001F8A4, 0xB),
                                               (0x0001F820, 0x185103)],
        0x280: r280[:48] + b12_clear + cfg + r280[50:] + b12_commit,
        0x281: rgroups[0x281],
    }
    B2B = dict(B2A)
    B2B[0x203] = port_window_bank(rgroups[0x203], cz203)
    B2B[0x281] = port_window_bank(rgroups[0x281], cz281)
    B2C = dict(B2B)
    B2C[0x201] = rgroups[0x201] + NBIF_201 + b0e_201 + b12_201
    B2C[0x280] = (r280[:48] + [b0e_280[0], b12_280[0]]
                  + b0e_clear[1:] + b12_clear[1:]
                  + cfg + b0e_commit + r280[50:] + b12_commit)

    return {
        'c1': C1, 'b2a': B2A, 'b2b': B2B, 'b2c': B2C,
        'robin_hdr': robin_hdr, 'robin_bh': robin_bh,
        'pol_map': pol_map, 'cz_pol281': cz_pol281,
        'rgroups': rgroups, 'layout': layout,
    }


# ---------------------------------------------------------------------------
# Policy mirroring (B2a+): the recipe changes two registers that the live
# policy lists (0x3a2011c: 0x87ff->0x107ff, 0x3e810: 0->6). They are patched
# in place inside the 0x45 container (size unchanged -> directory untouched);
# sha256(body) is recomputed and the RSA tail is zeroed like the gasket's.
# ---------------------------------------------------------------------------
POLICY_MIRRORS = [
    (0x280, 0x03A2011C, 0x87FF, 0x107FF),
    (0x210, 0x0003E810, 0x0, 6),
]


def _policy_record_offset(groups, want_type, addr, pol_off):
    for gi, (t, recs) in enumerate(groups):
        if t != want_type:
            continue
        for ri, (a, v) in enumerate(recs):
            if a == addr:
                return (pol_off + 0x100 + 0x40
                        + sum(8 + len(r) * 8 for _, r in groups[:gi])
                        + 8 + ri * 8)
    raise AssertionError(f'policy group {want_type:#x} record {addr:#x} '
                         'not found')


def apply_policy_mirrors(img, pol_map, cz_pol281, also_281, pol_off):
    pg = parse_policy_groups(bytes(img), pol_off + 0x100,
                             POLICY_BODY_LEN)
    for want_type, addr, old, new in POLICY_MIRRORS:
        for gi, (t, recs) in enumerate(pg):
            if t != want_type:
                continue
            for ri, (a, v) in enumerate(recs):
                if a == addr:
                    assert v == old, f'policy {addr:#x}: {v:#x} != {old:#x}'
                    off = (pol_off + 0x100 + 0x40
                           + sum(8 + len(r) * 8 for _, r in pg[:gi])
                           + 8 + ri * 8 + 4)
                    struct.pack_into('<I', img, off, new)
                    break
            else:
                continue
            break
        else:
            raise AssertionError(f'policy group {want_type:#x} not found')
    if also_281:
        for a, v in list(pol_map[0x281]):
            if a in cz_pol281:
                off = _policy_record_offset(pg, 0x281, a, pol_off)
                struct.pack_into('<I', img, off + 4, cz_pol281[a])
    body = bytes(img[pol_off + 0x100:
                    pol_off + 0x100 + POLICY_BODY_LEN])
    img[pol_off + 0xd0:pol_off + 0xf0] = hashlib.sha256(body).digest()
    sig = pol_off + 0x100 + POLICY_BODY_LEN
    img[sig:sig + 0x100] = b'\x00' * 0x100


# ---------------------------------------------------------------------------
# Recipe emission: per-level ordered write list of everything the merged
# gasket adds/changes relative to the LIVE gasket (the runtime replay applies
# exactly these; the flash images apply the full merged gasket at boot).
# ---------------------------------------------------------------------------
def emit_recipe(live_sha, cez_sha, L, out_path):
    rgroups = L['rgroups']
    robin_sets = {t: {(a, v) for a, v in recs} for t, recs in rgroups.items()}
    levels = {}
    for key, desc in (
            ('c1', 'bank-12 only (51 g0x201 + 5 g0x280 phase records)'),
            ('b2a', 'c1 + fabric config tail (NBIF bridges, DF windows, '
                    '0x3d20xxxx mirror) + VCN_SEG enable 0x3e810=6'),
            ('b2b', 'b2a + wide 0x32201xx window bank (g0x203/g0x281)'),
            ('b2c', 'b2b + bank-0e (second VCN instance) - full recipe')):
        writes = []
        for t in GROUP_ORDER:
            for a, v in L[key][t]:
                if (a, v) not in robin_sets[t]:
                    writes.append([t, a, v])
        levels[key] = {'description': desc, 'writes': writes}
    recipe = {
        'format': 1,
        'source': {
            'live_dump_sha256': live_sha,
            'donor_image_sha256': cez_sha,
            'note': 'SMN (addr, value) writes in application order; '
                    'group number is the SEC_GASKET group the record '
                    'comes from. Values are u32.',
        },
        'levels': levels,
    }
    with open(out_path, 'w') as f:
        json.dump(recipe, f, indent=1)
    return {k: len(levels[k]['writes']) for k in levels}


def validate_and_write(live, cez, L, out_dir, name, groups,
                       policy_touched, pol_map, cz_pol281):
    lay = L['layout']
    NEW_OFF = lay['new_off']          # noqa: N806 (local aliases keep the
    HOLE_SIZE = lay['hole_size']      # validated checks below untouched)
    GASKET_ENTRY_IDX = lay['gasket_idx']  # noqa: N806
    POLICY_OFF = lay['policy_off']    # noqa: N806
    img = bytearray(live)
    cont = build_container(L['robin_hdr'], L['robin_bh'],
                           [(t, groups[t]) for t in GROUP_ORDER])
    assert len(cont) <= HOLE_SIZE, (hex(len(cont)), hex(HOLE_SIZE))
    assert all(b == 0xFF for b in img[NEW_OFF:NEW_OFF + len(cont)]), \
        'hole not free - dump does not match the expected layout'
    img[NEW_OFF:NEW_OFF + len(cont)] = cont
    set_dir_entry(img, GASKET_ENTRY_IDX, 0x24, len(cont), 0xFF000000 | NEW_OFF)
    update_dir_checksum(img, DIR_COUNT)
    if policy_touched:
        apply_policy_mirrors(img, pol_map, cz_pol281,
                             name != 'testB2a_config_enable.bin', POLICY_OFF)

    path = os.path.join(out_dir, name)
    with open(path, 'wb') as f:
        f.write(img)
    sha = hashlib.sha256(img).hexdigest()

    # ---- validation ----
    checks = []

    def chk(label, ok, detail=''):
        checks.append((label, ok, detail))

    magic, cks, count, _ = struct.unpack('<4sIII', img[DIR_OFF:DIR_OFF + 0x10])
    calc = struct.unpack('<I', fletcher32(
        img[DIR_OFF + 8:DIR_OFF + 0x10 + count * 0x10]))[0]
    chk('dir magic/count/fletcher', magic == b'$PSP' and count == DIR_COUNT
        and calc == cks, f'count={count}')

    e = img[DIR_OFF + 0x10 + GASKET_ENTRY_IDX * 0x10:
            DIR_OFF + 0x10 + (GASKET_ENTRY_IDX + 1) * 0x10]
    chk('entry = 0x24 -> new container',
        e[0] == 0x24 and e[1] == 0 and e[2:4] == b'\x00\x00'
        and struct.unpack('<I', e[4:8])[0] == len(cont)
        and struct.unpack('<I', e[8:12])[0] == (0xFF000000 | NEW_OFF))

    h = img[NEW_OFF:NEW_OFF + 0x100]
    ss = struct.unpack('<I', h[0x14:0x18])[0]
    body = img[NEW_OFF + 0x100:NEW_OFF + 0x100 + ss]
    chk('container $PS1 + sha256(body) + zero sig',
        h[0x10:0x14] == b'$PS1'
        and hashlib.sha256(body).digest() == bytes(h[0xd0:0xf0])
        and all(b == 0 for b in img[NEW_OFF + 0x100 + ss:
                                   NEW_OFF + 0x100 + ss + 0x100]),
        f'body={ss:#x}')

    _, gg = parse_groups(bytes(img), NEW_OFF)
    gd = dict(gg)
    n12 = sum(1 for a, _ in gd[0x201] if B12_LO <= a <= B12_HI)
    n12b = sum(1 for a, _ in gd[0x280] if B12_LO <= a <= B12_HI)
    chk('bank-12 present (51/5)', n12 == 51 and n12b == 5,
        f'0x201={n12} 0x280={n12b}')

    if name != 'testC1_probe_gasket.bin':
        seq = [(a, v) for a, v in gd[0x280]
               if (a, v) in ((0x03A2011C, 0x107FF), (0x03A20124, 0x10FFF),
                             (0x03A20120, 0xFFFF0000),
                             (0x03A20128, 0xFFFF0000),
                             (0x03D2011C, 0x107FF),
                             (0x01C788, 0xFF), (0x01C760, 0xFF400000))]
        chk('fabric config tail ported', len(seq) == 7, f'found={len(seq)}')
        chk('0x1c78c=0x107 present (0x201)', dict(gd[0x201]).get(0x01C78C) == 0x107)
        g210 = dict(gd[0x210])
        chk('0x3e810=6 + 1f8a4/1f820',
            g210.get(0x0003E810) == 6 and g210.get(0x0001F8A4) == 0xB
            and g210.get(0x0001F820) == 0x185103)
    if name == 'testB2b_windows.bin' or name == 'testB2c_bank0e_full.bin':
        g281 = dict((a, v) for a, v in gd[0x281])
        g203 = dict((a, v) for a, v in gd[0x203])
        chk('windows ported (gasket)',
            g281.get(0x0322011C) == 0x103FF
            and g203.get(0x0322011C) == 0x10000
            and g281.get(0x03220120) == 0xFFFF0000)
    if name == 'testB2c_bank0e_full.bin':
        n0e = sum(1 for a, _ in gd[0x201] if B0E_LO <= a <= B0E_HI)
        n0eb = sum(1 for a, _ in gd[0x280] if B0E_LO <= a <= B0E_HI)
        chk('bank-0e present (19/5)', n0e == 19 and n0eb == 5,
            f'0x201={n0e} 0x280={n0eb}')

    if policy_touched:
        pg = parse_policy_groups(bytes(img), POLICY_OFF + 0x100,
                                POLICY_BODY_LEN)
        pm = dict(pg)
        p210 = dict(pm[0x210])
        p280vals = [v for a, v in pm[0x280] if a == 0x03A2011C]
        chk('policy mirrored (3e810=6, 3a2011c=0x107ff)',
            p210.get(0x0003E810) == 6 and p280vals == [0x107FF])
        if name in ('testB2b_windows.bin', 'testB2c_bank0e_full.bin'):
            p281 = dict((a, v) for a, v in pm[0x281])
            chk('policy 0x281 mirrored',
                p281.get(0x0322011C) == cz_pol281.get(
                    0x0322011C, p281.get(0x0322011C)))
        pbody = bytes(img[POLICY_OFF + 0x100:
                         POLICY_OFF + 0x100 + POLICY_BODY_LEN])
        chk('policy sha256(body) + zero sig',
            hashlib.sha256(pbody).digest() == bytes(
                img[POLICY_OFF + 0xd0:POLICY_OFF + 0xf0])
            and all(b == 0 for b in img[POLICY_OFF + 0x100 + POLICY_BODY_LEN:
                                       POLICY_OFF + 0x100 + POLICY_BODY_LEN
                                       + 0x100]))
    else:
        chk('policy untouched == live',
            bytes(img[POLICY_OFF:POLICY_OFF + 0x100 + POLICY_BODY_LEN + 0x100])
            == bytes(live[POLICY_OFF:POLICY_OFF + 0x100 + POLICY_BODY_LEN
                          + 0x100]))

    # byte-diff vs the input dump
    diff_ranges = []
    in_diff = False
    for i in range(len(img)):
        if img[i] != live[i]:
            if not in_diff:
                diff_ranges.append([i, i])
                in_diff = True
            else:
                diff_ranges[-1][1] = i
        else:
            in_diff = False
    merged = []
    for r in diff_ranges:
        if merged and r[0] - merged[-1][1] <= 16:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    allowed = [lambda s, e: NEW_OFF <= s and e < NEW_OFF + HOLE_SIZE,
               lambda s, e: DIR_OFF + 4 <= s and e < DIR_OFF + 12,
               lambda s, e: (DIR_OFF + 0x10 + GASKET_ENTRY_IDX * 0x10 <= s
                             and e < DIR_OFF + 0x10
                             + (GASKET_ENTRY_IDX + 1) * 0x10)]
    if policy_touched:
        allowed.append(lambda s, e: POLICY_OFF <= s
                       and e < POLICY_OFF + 0x100 + POLICY_BODY_LEN + 0x100)
    ok = all(any(f(s, e) for f in allowed) for s, e in merged)
    chk('byte-diff limited to expected regions', ok,
        'ranges: ' + ', '.join(f'{s:#x}-{e:#x}' for s, e in merged))

    n_ok = sum(1 for _, o, _ in checks if o)
    print(f'\n== {name} container={len(cont):#x} sha256={sha}')
    for label, o, detail in checks:
        print(f'   {"PASS" if o else "FAIL"} {label}'
              + (f' :: {detail}' if detail and not o else ''))
    print(f'   checks: {n_ok}/{len(checks)}')
    assert n_ok == len(checks), name + ': validation failed'
    return sha, len(cont)


def main():
    ap = argparse.ArgumentParser(
        description='BC250 VCN unlock image-ladder builder/validator')
    ap.add_argument('--live', required=True,
                    help='16MB SPI dump of YOUR board (verified stock '
                         'builds: P3.00 / P5.00 lineage; the layout is '
                         'auto-detected)')
    ap.add_argument('--cezanne', required=True,
                    help='donor image A3MSTX_3.70E (Cezanne working sibling)')
    ap.add_argument('--out', default='images', help='output directory')
    ap.add_argument('--emit-recipe', default=None,
                    help='also write the runtime recipe JSON to this path')
    args = ap.parse_args()

    live = bytearray(open(args.live, 'rb').read())
    cez = open(args.cezanne, 'rb').read()
    os.makedirs(args.out, exist_ok=True)
    L = build_ladders(live, cez)
    lay = L['layout']
    print('detected layout: gasket @%#x (entry %d), policy @%#x (entry %d),'
          ' hole @%#x' % (lay['gasket_off'], lay['gasket_idx'],
                          lay['policy_off'], lay['policy_idx'],
                          lay['new_off']))

    results = []
    for name, key in (('testC1_probe_gasket.bin', 'c1'),
                      ('testB2a_config_enable.bin', 'b2a'),
                      ('testB2b_windows.bin', 'b2b'),
                      ('testB2c_bank0e_full.bin', 'b2c')):
        sha, size = validate_and_write(
            live, cez, L, args.out, name, L[key],
            policy_touched=key != 'c1',
            pol_map=L['pol_map'], cz_pol281=L['cz_pol281'])
        results.append((name, size, sha))

    print('\nAll ladder images built and validated.')
    with open(os.path.join(args.out, 'SHA256SUMS.txt'), 'w') as f:
        for name, size, sha in results:
            f.write(f'{sha}  {name}  (gasket container {size:#x})\n')

    if args.emit_recipe:
        counts = emit_recipe(
            hashlib.sha256(live).hexdigest(),
            hashlib.sha256(cez).hexdigest(),
            L, args.emit_recipe)
        print('recipe levels:', counts, '->', args.emit_recipe)


if __name__ == '__main__':
    main()
