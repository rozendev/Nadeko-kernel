#!/usr/bin/env python3
"""
Rozen Safe Tune-able Overclock Patch for MT6762 / MT6765 (Redmi 10A / blossom)

- Cluster L (Big): smooth 100 MHz stepped ladder up to 2601 MHz @ 1.150V (pv=101)
  Steps [0..7]: 2601, 2501, 2401, 2301, 2201, 2101 (stock), 1961, 1868 MHz
  Idle [8..15]: UNTOUCHED (stays down to 400 MHz for stock idle battery life)
- Cluster LL (Little): mild OC up to 1800 MHz @ 1.119V (pv=96) with proper post_div=1
  Steps [16..18]: 1800, 1650, 1500 (stock) MHz
  Idle [19..31]: UNTOUCHED (stays down to 300 MHz)
- Safe Boot Cap in mtk_cpufreq_main.c:
  Boots safely capped at stock max (2101 MHz L / 1500 MHz LL) so silicon limits
  can never cause a bootloop. Userspace can tune live up to 2601 / 1800 MHz via
  standard cpufreq scaling_max_freq (Franco Kernel Manager, SmartPack, Termux).
"""

import re
import sys

CPUFREQ_DIR = "drivers/misc/mediatek/base/power/cpufreq_v1/src/"
MACH_DIR = CPUFREQ_DIR + "mach/mt6765/"

# ---- Tunable ceiling (safe < 3 GHz, max 1.150V) ----
BOOT_CAP_L_KHZ = 2101000
BOOT_CAP_LL_KHZ = 1500000

# (freq_mhz, min_pv, post_div, clk_div)
L_LADDER = [
    (2601, 101, 1, 1),  # idx 0: 1.15000V
    (2501,  99, 1, 1),  # idx 1: 1.13750V
    (2401,  97, 1, 1),  # idx 2: 1.12500V
    (2301,  96, 1, 1),  # idx 3: 1.11875V (stock max voltage)
    (2201,  92, 1, 1),  # idx 4: 1.09375V
    (2101,  88, 1, 1),  # idx 5: 1.06875V (stock C62 max freq)
    (1961,  81, 1, 1),  # idx 6: 1.02500V
    (1868,  69, 1, 1),  # idx 7: 0.95000V
]

LL_LADDER = [
    (1800, 96, 1, 1),   # idx 16: 1.11875V (post_div=1 required for >1500 MHz!)
    (1650, 90, 1, 1),   # idx 17: 1.08125V (post_div=1 required for >1500 MHz!)
    (1500, 84, 2, 1),   # idx 18: 1.04375V (stock C62 LL max freq)
]

SEGMENTS = {
    "c65Tbl": "C65",
    "c62Tbl": "C62",
    "c62lyTbl": "C62LY",
    "c62dTbl": "C62D",
    "c62dlyTbl": "C62DLY",
}


def pv_to_volt_10uv(pv: int) -> int:
    # MT6765 Vproc formula: 0.60000V + (pv - 13) * 6.25mV, in units of 10uV
    return 60000 + (pv - 13) * 625


def patch_pv_table() -> dict:
    path = MACH_DIR + "mtk_cpufreq_opp_pv_table.h"
    lines = open(path).read().split("\n")
    applied_pv = {}  # (seg, cluster, idx) -> (freq_mhz, final_pv)

    tbl, idx, patched = None, 0, 0
    for n, line in enumerate(lines):
        m = re.match(r"static unsigned int (\w+)\[", line)
        if m:
            tbl, idx = m.group(1), 0
            continue
        r = re.match(r"(\s*\{\s*)(\d+)(,\s*)(\d+)(,\s*)(\d+)(,\s*)(\d+)(\s*\}.*)", line)
        if r and tbl:
            if tbl in SEGMENTS:
                seg = SEGMENTS[tbl]
                orig_pv = int(r.group(4))
                entry = None
                if 0 <= idx < len(L_LADDER):
                    entry = L_LADDER[idx]
                    cluster, cidx = "L", idx
                elif 16 <= idx < 16 + len(LL_LADDER):
                    entry = LL_LADDER[idx - 16]
                    cluster, cidx = "LL", idx - 16

                if entry is not None:
                    freq, min_pv, post_div, clk_div = entry
                    # Never undervolt low-yield (*LY) bins below their stock pv
                    final_pv = max(orig_pv, min_pv)
                    lines[n] = (
                        f"{r.group(1)}{freq}{r.group(3)}{final_pv}"
                        f"{r.group(5)}{post_div}{r.group(7)}{clk_div}{r.group(9)}"
                    )
                    applied_pv[(seg, cluster, cidx)] = (freq, final_pv)
                    patched += 1
            idx += 1

    expected = len(SEGMENTS) * (len(L_LADDER) + len(LL_LADDER))
    assert patched == expected, f"pv_table: patched {patched}, expected {expected}"
    open(path, "w").write("\n".join(lines))
    return applied_pv


def patch_opp_table(applied_pv: dict) -> int:
    path = MACH_DIR + "mtk_cpufreq_opp_table.h"
    text = open(path).read()
    count = 0

    for (seg, cluster, cidx), (freq_mhz, pv) in applied_pv.items():
        freq_khz = freq_mhz * 1000
        volt_10uv = pv_to_volt_10uv(pv)

        f_macro = f"CPU_DVFS_FREQ{cidx}_{cluster}_{seg}"
        v_macro = f"CPU_DVFS_VOLT{cidx}_VPROC_{cluster}_{seg}"

        text, nf = re.subn(
            rf"(#define\s+{f_macro}\s+)\d+\b",
            rf"\g<1>{freq_khz}",
            text,
        )
        assert nf == 1, f"{f_macro}: expected 1 match, got {nf}"

        text, nv = re.subn(
            rf"(#define\s+{v_macro}\s+)\d+\b",
            rf"\g<1>{volt_10uv}",
            text,
        )
        assert nv == 1, f"{v_macro}: expected 1 match, got {nv}"
        count += 2

    open(path, "w").write(text)
    return count


def patch_safe_boot_cap() -> None:
    path = CPUFREQ_DIR + "mtk_cpufreq_main.c"
    text = open(path).read()

    if "rozen_oc_cap_khz" in text:
        print("Safe Boot Cap already patched in mtk_cpufreq_main.c, skipping.")
        return

    # 1. Helper variables & functions right before _mt_cpufreq_set (used by _mt_cpufreq_set,
    #    ppm_limit_callback, _mt_cpufreq_verify, and _mt_cpufreq_pdrv_init)
    helper_target = "static void _mt_cpufreq_set(struct cpufreq_policy *policy,"
    helper_code = f"""/* Rozen Safe Boot Cap: boot at stock max, live tune-able via scaling_max_freq */
static unsigned int rozen_oc_cap_khz[2] = {{ {BOOT_CAP_L_KHZ}, {BOOT_CAP_LL_KHZ} }};
static int rozen_ppm_min[2] = {{ 15, 15 }};
static int rozen_ppm_max[2] = {{ 0, 0 }};
static bool rozen_oc_ready[2] = {{ false, false }};

static int rozen_oc_cap_idx(unsigned int id)
{{
\tstruct mt_cpu_dvfs *p;
\tint idx;

\tif (id >= 2)
\t\treturn 0;
\tp = id_to_cpu_dvfs(id);
\tif (!p || !p->opp_tbl)
\t\treturn 0;
\tidx = _search_available_freq_idx(p, rozen_oc_cap_khz[id],
\t\t\t\t\t CPUFREQ_RELATION_H);
\treturn (idx < 0) ? 0 : idx;
}}

static void rozen_oc_apply_boot_cap(void)
{{
\tunsigned int i;

\tfor (i = 0; i < 2; i++) {{
\t\tstruct mt_cpu_dvfs *p = id_to_cpu_dvfs(i);
\t\tstruct cpufreq_policy *policy;
\t\tunsigned int max_hw;

\t\tif (!p || !p->opp_tbl)
\t\t\tcontinue;
\t\tmax_hw = cpu_dvfs_get_max_freq(p);
\t\tif (rozen_oc_cap_khz[i] > max_hw)
\t\t\trozen_oc_cap_khz[i] = max_hw;
\t\tpolicy = cpufreq_cpu_get(p->cpu_id);
\t\tif (policy) {{
\t\t\tdown_write(&policy->rwsem);
\t\t\tpolicy->user_policy.max = rozen_oc_cap_khz[i];
\t\t\tup_write(&policy->rwsem);
\t\t\tcpufreq_update_policy(p->cpu_id);
\t\t\tcpufreq_cpu_put(policy);
\t\t}}
\t\trozen_oc_ready[i] = true;
#ifdef CONFIG_HYBRID_CPU_DVFS
\t\t{{
\t\t\tint cap_idx = rozen_oc_cap_idx(i);
\t\t\tint min_idx = rozen_ppm_min[i] < cap_idx ? cap_idx : rozen_ppm_min[i];
\t\t\tint max_idx = rozen_ppm_max[i] < cap_idx ? cap_idx : rozen_ppm_max[i];
\t\t\tcpuhvfs_set_min_max(i, min_idx, max_idx);
\t\t}}
#endif
\t}}
}}

"""
    assert text.count(helper_target) == 1, "helper_target not unique"
    text = text.replace(helper_target, helper_code + helper_target, 1)

    # 2. Clamp normal DVFS path in _mt_cpufreq_set()
    set_target = "\ttarget_freq = cpu_dvfs_get_freq_by_idx(p, new_opp_idx);"
    set_replacement = (
        "\tif (p->id < 2) {\n"
        "\t\tint cap_idx = rozen_oc_cap_idx(p->id);\n"
        "\t\tif (new_opp_idx < cap_idx)\n"
        "\t\t\tnew_opp_idx = cap_idx;\n"
        "\t}\n"
        "\ttarget_freq = cpu_dvfs_get_freq_by_idx(p, new_opp_idx);"
    )
    assert text.count(set_target) == 1, "set_target not unique"
    text = text.replace(set_target, set_replacement, 1)

    # 3. Clamp PPM HVFS path in ppm_limit_callback()
    ppm_target = """#ifdef CONFIG_HYBRID_CPU_DVFS
\tfor (i = 0; i < ppm->cluster_num; i++) {
\t\tif (ppm->cpu_limit[i].has_advise_freq)
\t\t\tcpuhvfs_set_min_max(i,
\t\t\t\tppm->cpu_limit[i].advise_cpufreq_idx,
\t\t\t\tppm->cpu_limit[i].advise_cpufreq_idx);
\t\telse
\t\t\tcpuhvfs_set_min_max(i,
\t\t\t\tppm->cpu_limit[i].min_cpufreq_idx,
\t\t\t\tppm->cpu_limit[i].max_cpufreq_idx);
\t}"""
    ppm_replacement = """#ifdef CONFIG_HYBRID_CPU_DVFS
\tfor (i = 0; i < ppm->cluster_num; i++) {
\t\tint min_idx, max_idx;

\t\tif (ppm->cpu_limit[i].has_advise_freq) {
\t\t\tmin_idx = ppm->cpu_limit[i].advise_cpufreq_idx;
\t\t\tmax_idx = min_idx;
\t\t} else {
\t\t\tmin_idx = ppm->cpu_limit[i].min_cpufreq_idx;
\t\t\tmax_idx = ppm->cpu_limit[i].max_cpufreq_idx;
\t\t}
\t\tif (i < 2) {
\t\t\tint cap_idx = rozen_oc_cap_idx(i);

\t\t\trozen_ppm_min[i] = min_idx;
\t\t\trozen_ppm_max[i] = max_idx;
\t\t\tif (max_idx < cap_idx)
\t\t\t\tmax_idx = cap_idx;
\t\t\tif (min_idx < cap_idx)
\t\t\t\tmin_idx = cap_idx;
\t\t}
\t\tcpuhvfs_set_min_max(i, min_idx, max_idx);
\t}"""
    assert text.count(ppm_target) == 1, "ppm_target not unique"
    text = text.replace(ppm_target, ppm_replacement, 1)

    # 4. Sync live scaling_max_freq updates from Kernel Manager / sysfs in _mt_cpufreq_verify()
    verify_target = """\tret = cpufreq_frequency_table_verify(policy, p->freq_tbl_for_cpufreq);

\treturn ret;"""
    verify_replacement = """\tret = cpufreq_frequency_table_verify(policy, p->freq_tbl_for_cpufreq);
\tif (!ret && p->id < 2 && rozen_oc_ready[p->id] &&
\t    policy->max != rozen_oc_cap_khz[p->id]) {
\t\trozen_oc_cap_khz[p->id] = policy->max;
#ifdef CONFIG_HYBRID_CPU_DVFS
\t\t{
\t\t\tint cap_idx = rozen_oc_cap_idx(p->id);
\t\t\tint min_idx = rozen_ppm_min[p->id] < cap_idx ? cap_idx : rozen_ppm_min[p->id];
\t\t\tint max_idx = rozen_ppm_max[p->id] < cap_idx ? cap_idx : rozen_ppm_max[p->id];
\t\t\tcpuhvfs_set_min_max(p->id, min_idx, max_idx);
\t\t}
#endif
\t}

\treturn ret;"""
    assert text.count(verify_target) == 1, "verify_target not unique"
    text = text.replace(verify_target, verify_replacement, 1)

    # 5. Apply safe boot cap right after platform_driver_register() in _mt_cpufreq_pdrv_init()
    init_target = """\tif (ret) {
\t\ttag_pr_notice("fail to register cpufreq driver @ %s()\\n",
\t\t__func__);
#ifndef CPU_DVFS_DT_REG
\t\tplatform_device_unregister(&_mt_cpufreq_pdev);
#endif
\t}

\treturn ret;"""
    init_replacement = """\tif (ret) {
\t\ttag_pr_notice("fail to register cpufreq driver @ %s()\\n",
\t\t__func__);
#ifndef CPU_DVFS_DT_REG
\t\tplatform_device_unregister(&_mt_cpufreq_pdev);
#endif
\t} else {
\t\trozen_oc_apply_boot_cap();
\t}

\treturn ret;"""
    assert text.count(init_target) == 1, "init_target not unique"
    text = text.replace(init_target, init_replacement, 1)

    open(path, "w").write(text)


if __name__ == "__main__":
    applied = patch_pv_table()
    opp_defs = patch_opp_table(applied)
    patch_safe_boot_cap()
    print(
        f"Rozen OC patch OK: L 2101..2601MHz @ max 1.150V, LL 1500..1800MHz @ 1.119V "
        f"(Safe Boot Cap {BOOT_CAP_L_KHZ // 1000}/{BOOT_CAP_LL_KHZ // 1000}MHz); "
        f"{len(applied)} pv rows, {opp_defs} opp defines, safe-boot cap installed."
    )
