#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BC250 VCN unlock - RUNTIME replay (no flashing needed).

Applies one ladder level of the VCN unlock recipe (vcn_unlock_recipe.json)
directly to the live system through the SMU SMN write primitive, then reads
the written registers back and, optionally, probes the VCN MMIO space.

This tests the SAME register set the flash images would program at boot,
without touching the SPI flash. Reversible: a power cycle restores the
factory state (SMN registers are volatile).

Prerequisites (Linux, on the BC250 itself, root):
  * bc250-smu-unlock   (env BC250_SMU_PATH, default ~/bc250-smu-unlock)
      provides the Bc250Smu driver + secure-access unlock + smn_write32.
  * optional: daveconde-bc250-vcn-enable (env BC250_VCN_PATH) for the MMIO
      probe phase. If absent, the script stops after the SMN readback.

Hardware-safety facts learned from earlier runs and community reports:
  * The a1v2 full 1461-write run never completed; do not cite it as a
    completed write test.
  * The first closed-bank write (c1, bank 12) wedges the SMU mailbox on
    stock P3.00 (community report 2026-09-02): this is the expected
    result of level c1. Recovery is a power cycle.
  * The unlock raises the SMU power profile (vddcr); the script snapshots
    the six touched registers and restores them before continuing.
  * A VCN MMIO read while the fabric is still CLOSED can hard-hang the
    board. The MMIO probe therefore runs in a subprocess with a timeout,
    and ALL results are already saved to disk before it starts. A hang
    here is recoverable with a power cycle - and is itself a data point
    (fabric still closed).

Usage:
  sudo BC250_SMU_PATH=/opt/bc250-smu-unlock python3 replay_vcn_unlock.py \
      --recipe vcn_unlock_recipe.json --level c1 --out c1_result.json

Exit codes: 0 = VCN MMIO alive; 2 = MMIO dead/closed; 3 = write failure;
4 = SMU died; 5 = setup error.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SMU_LIB = Path(os.environ.get(
    'BC250_SMU_PATH',
    str(Path.home() / 'bc250-smu-unlock')))
VCN_LIB = os.environ.get('BC250_VCN_PATH', '')

# registers the SMU unlock itself touches (snapshot + restore)
FIXUP_REGS = [0x7B38, 0x19780, 0x19784, 0x19788, 0x1978C, 0x17E1C]

# VCN MMIO probe ladder (dword offsets, segment)
MMIO_PROBES = [
    ('UVD_PGFSM_CONFIG', 0x0000, 1), ('UVD_PGFSM_STATUS', 0x0001, 1),
    ('UVD_POWER_STATUS', 0x0004, 1), ('CC_UVD_HARVESTING', 0x0007, 1),
    ('UVD_JPEG_POWER_STATUS', 0x000A, 1), ('UVD_MASTINT_EN', 0x0200, 1),
    ('UVD_STATUS', 0x026F, 1), ('UVD_VERSION', 0x05C9, 1),
    ('UVD_NO_OP', 0x05BF, 1), ('UVD_JPEG_CNTL', 0x0080, 0),
    ('UVD_JRBC_STATUS', 0x0109, 0),
]


def smu_read(smu, a):
    try:
        v = smu.smu_read(a)
        return v[0] if v else None
    except Exception as e:
        return 'ERR:%s' % type(e).__name__


def smn_read(smu, a):
    try:
        return smu.smn_read32(a)
    except Exception as e:
        return 'ERR:%s' % type(e).__name__


def save(path, res):
    Path(path).write_text(json.dumps(res, indent=1))
    print('[*] saved %s' % path, flush=True)


def fmt(v):
    return v if isinstance(v, str) else hex(v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--recipe', default='vcn_unlock_recipe.json')
    ap.add_argument('--level', required=True,
                    choices=['c1', 'b2a', 'b2b', 'b2c'])
    ap.add_argument('--out', default=None,
                    help='result JSON path (default <level>_result.json)')
    ap.add_argument('--mmio-timeout', type=int, default=60)
    ap.add_argument('--skip-mmio', action='store_true',
                    help='stop after the SMN readback phase')
    args = ap.parse_args()

    out_path = args.out or ('%s_result.json' % args.level)
    mmio_out = str(Path(out_path).with_suffix('.mmio.json'))

    recipe = json.loads(Path(args.recipe).read_text())
    if args.level not in recipe['levels']:
        print('level %s not in recipe' % args.level)
        return 5
    writes = recipe['levels'][args.level]['writes']
    print('=== BC250 VCN runtime replay: level %s '
          '(%d writes) ===' % (args.level, len(writes)), flush=True)

    res = {'level': args.level, 'phase': 'start',
           'recipe_source': recipe.get('source', {}),
           'n_writes': len(writes), 't_start': time.time()}
    save(out_path, res)

    sys.path.insert(0, str(SMU_LIB))
    try:
        import unlock
        from bc250_smu import Bc250Smu
    except Exception as e:
        print('FATAL: cannot import bc250-smu-unlock from %s '
              '(set BC250_SMU_PATH): %s' % (SMU_LIB, e))
        res['error'] = 'import: %s' % e
        res['phase'] = 'import_failed'
        save(out_path, res)
        return 5

    smu = Bc250Smu()
    try:
        if not smu.alive():
            print('FATAL: SMU not alive')
            res['phase'] = 'smu_dead'
            save(out_path, res)
            return 4
        print('[*] SMU alive', flush=True)

        # ---- phase U: unlock + fixup restore -------------------------------
        snap = {a: smu_read(smu, a) for a in FIXUP_REGS}
        res['snap_before'] = {hex(k): fmt(v) for k, v in snap.items()}
        res['phase'] = 'unlock'
        save(out_path, res)
        if not smu.secure_access_enabled():
            unlock.smu = smu
            unlock.unlock(smu)
            if not smu.secure_access_enabled():
                print('FATAL: secure SMU path did not open')
                res['phase'] = 'unlock_failed'
                save(out_path, res)
                return 5
        print('[*] secure SMN path open', flush=True)
        for a, v in snap.items():
            if isinstance(v, int):
                try:
                    smu.smu_write32(a, v)
                except Exception as e:
                    print('  fixup restore %#x fail: %s' % (a, e),
                          flush=True)

        # ---- phase W: recipe writes -----------------------------------------
        res['phase'] = 'writes'
        save(out_path, res)
        t0 = time.time()
        ok = 0
        for idx, (grp, a, v) in enumerate(writes):
            try:
                smu.smn_write32(a, v)
                ok += 1
            except Exception as e:
                print('WRITE FAIL [%d] group %#x %#010x <- %#010x: %s'
                      % (idx, grp, a, v, e), flush=True)
                res['write_fail'] = {'idx': idx, 'group': grp,
                                     'addr': hex(a), 'value': hex(v),
                                     'error': str(e)}
                res['ok_writes'] = ok
                res['phase'] = 'write_failed'
                save(out_path, res)
                return 3
            if idx % 50 == 49:
                if not smu.alive():
                    print('SMU DIED after %d writes' % ok, flush=True)
                    res['phase'] = 'smu_died'
                    res['ok_writes'] = ok
                    save(out_path, res)
                    return 4
                print('  [%d/%d] t=%.1fs' % (ok, len(writes),
                                            time.time() - t0), flush=True)
        print('[*] writes done: %d/%d in %.1fs'
              % (ok, len(writes), time.time() - t0), flush=True)
        res['ok_writes'] = ok

        # ---- phase R: SMN readback (all unique addresses, last value wins) ---
        res['phase'] = 'readback'
        save(out_path, res)
        expect = {}
        for grp, a, v in writes:
            expect[a] = v
        rb = {}
        match = 0
        for a, v in expect.items():
            r = smn_read(smu, a)
            rb[hex(a)] = fmt(r)
            if isinstance(r, int) and r == v:
                match += 1
        res['readback'] = rb
        res['readback_match'] = '%d/%d' % (match, len(expect))
        print('[*] SMN readback match: %d/%d' % (match, len(expect)),
              flush=True)
        if not smu.alive():
            res['phase'] = 'smu_died_readback'
            save(out_path, res)
            return 4

        # ---- phase M: MMIO probe (subprocess, may hard-hang) ------------------
        if args.skip_mmio or not VCN_LIB:
            res['phase'] = 'done_no_mmio'
            res['verdict'] = 'SMN done; MMIO phase skipped'
            save(out_path, res)
            print('=== SMN replay complete; MMIO probe skipped ===')
            return 0
        res['phase'] = 'mmio_subprocess'
        save(out_path, res)
        code = (
            "import sys, json, time\n"
            "sys.path.insert(0, %r)\n"
            "import enable_vcn as ev\n"
            "d = ev.VcnDirect()\n"
            "probes = %r\n"
            "out = {}\n"
            "for name, off, seg in probes:\n"
            "    mmio = ((ev.VCN_SEG1_DW if seg else ev.VCN_SEG0_DW) + off) * 4\n"
            "    t0 = time.time()\n"
            "    try:\n"
            "        v = d.rd(mmio)\n"
            "    except Exception as e:\n"
            "        v = 'ERR:%%s' %% type(e).__name__\n"
            "    out[name] = v if isinstance(v, str) else hex(v)\n"
            "    out[name + '_t'] = round(time.time() - t0, 3)\n"
            "    print('  %%s = %%s' %% (name, out[name]), flush=True)\n"
            "json.dump(out, open(%r, 'w'), indent=1)\n"
            "print('MMIO done', flush=True)\n"
        ) % (VCN_LIB, MMIO_PROBES, mmio_out)
        print('[*] MMIO probe in subprocess (board may hang here '
              'if the fabric is still closed - power cycle to recover):',
              flush=True)
        try:
            p = subprocess.run([sys.executable, '-c', code],
                               timeout=args.mmio_timeout)
            mm_status = 'exit %d' % p.returncode
        except subprocess.TimeoutExpired:
            mm_status = ('TIMEOUT - MMIO read hung the board; '
                        'fabric still closed. Power-cycle to recover. '
                        'SMN results above are already saved.')
        res['mmio_status'] = mm_status
        mm = {}
        try:
            mm = json.loads(Path(mmio_out).read_text())
        except Exception:
            pass
        res['mmio'] = mm
        vals = [v for k, v in mm.items()
                if not k.endswith('_t') and isinstance(v, str)
                and v.startswith('0x')]
        any_alive = bool(vals) and any(v != '0xffffffff' for v in vals)
        res['any_alive'] = any_alive
        res['phase'] = 'done'
        save(out_path, res)
        print('=== VERDICT: any_alive=%s ===' % any_alive, flush=True)
        return 0 if any_alive else 2
    finally:
        try:
            smu.close()
        except Exception:
            pass


if __name__ == '__main__':
    raise SystemExit(main())
