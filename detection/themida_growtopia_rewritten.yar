/*
 * ============================================================================
 *  Rewritten heuristic — Themida-packed "Growtopia bot" family
 * ============================================================================
 *  Defensive detection rules only. Derived from a static, read-only triage.
 *
 *  Design notes for app integration
 *  -------------------------------
 *  * YARA has no variables, so "configuration" is expressed as SEPARATE rules.
 *    An application can enable/disable individual rules by name, or compile
 *    only the ones it needs.
 *  * Rule names are stable identifiers, e.g.:
 *        THEMIDA_GT_strict     -> needs plaintext Growtopia strings (high conf)
 *        THEMIDA_GT_nostrings  -> works on encrypted samples (recommended)
 *        THEMIDA_GT_portable   -> no modules required (best for embedding)
 *        THEMIDA_GT_hash       -> exact sample match
 *  * Thresholds (size, entropy, section count) are intentionally conservative.
 *
 *  Requires YARA >= 4.2.0 for rules that use the `pe` / `math` modules.
 *  The THEMIDA_GT_portable rule works on any YARA build.
 * ============================================================================
 */

import "pe"
import "math"
import "hash"


/* ---------------------------------------------------------------------------
 * STRICT — high confidence. Requires the brand string in plaintext, so it
 * only fires on unpacked/partially-obfuscated builds.
 * ------------------------------------------------------------------------- */
rule THEMIDA_GT_strict
{
    meta:
        author      = "aokihub defensive triage"
        description = "Themida-packed GUI binary containing plaintext 'Growtopia' strings"
        category    = "heuristic"
        confidence  = "high"
        date        = "2026-12-13"
        tlp         = "amber"
        ref         = "lucifer_v2.89_triage_report.md"

    strings:
        $mz          = { 4D 5A }
        $sec_themida = ".themida" ascii
        $sec_boot    = ".boot"    ascii
        $gt_a        = "Growtopia" ascii nocase
        $gt_w        = "Growtopia" wide  nocase

    condition:
        $mz at 0
        and filesize > 2MB
        and pe.is_pe
        and pe.number_of_sections >= 8
        and $sec_themida
        and $sec_boot
        and ($gt_a or $gt_w)
        and for any i in (0 .. pe.number_of_sections - 1) :
            (
                pe.sections[i].raw_data_size > 0x1000
                and math.entropy(
                        pe.sections[i].raw_data_offset,
                        pe.sections[i].raw_data_size) > 7.20
            )
}


/* ---------------------------------------------------------------------------
 * NO-STRINGS — catches the actual sample. Does NOT depend on plaintext
 * "Growtopia" text (Themida encrypts it). Relies on the Themida section pair
 * (.themida + .boot), x64 GUI subsystem, size and per-section entropy.
 * ------------------------------------------------------------------------- */
rule THEMIDA_GT_nostrings
{
    meta:
        author      = "aokihub defensive triage"
        description = "Themida-packed x64 GUI binary, no plaintext strings required"
        category    = "heuristic"
        confidence  = "medium-high"
        date        = "2026-12-13"
        tlp         = "amber"

    strings:
        $mz          = { 4D 5A }
        $sec_themida = ".themida" ascii
        $sec_boot    = ".boot"    ascii

    condition:
        $mz at 0
        and filesize > 5MB
        and pe.is_pe
        and pe.machine == pe.MACHINE_AMD64
        and pe.subsystem == pe.SUBSYSTEM_WINDOWS_GUI
        and pe.number_of_sections >= 8
        and $sec_themida
        and $sec_boot
        and for any i in (0 .. pe.number_of_sections - 1) :
            (
                pe.sections[i].raw_data_size > 0x2000
                and math.entropy(
                        pe.sections[i].raw_data_offset,
                        pe.sections[i].raw_data_size) > 7.30
            )
}


/* ---------------------------------------------------------------------------
 * PORTABLE — no `pe`/`math` modules. Best for embedding in an app or in
 * engines without module support. Lower precision than the entropy rules.
 * ------------------------------------------------------------------------- */
rule THEMIDA_GT_portable
{
    meta:
        author      = "aokihub defensive triage"
        description = "Themida section-marker pair (.themida + .boot) in a large PE"
        category    = "heuristic"
        confidence  = "low-medium"
        date        = "2026-12-13"
        tlp         = "amber"

    strings:
        $mz          = { 4D 5A }
        $sec_themida = ".themida" ascii
        $sec_boot    = ".boot"    ascii

    condition:
        $mz at 0
        and filesize > 5MB
        and $sec_themida
        and $sec_boot
}


/* ---------------------------------------------------------------------------
 * HASH — exact match for the analysed sample. Highest confidence.
 * ------------------------------------------------------------------------- */
rule THEMIDA_GT_hash
{
    meta:
        author      = "aokihub defensive triage"
        description = "Exact SHA-256 of the analysed Lucifer v2.89 executable"
        category    = "hash"
        confidence  = "definitive"
        date        = "2026-12-13"
        tlp         = "amber"

    condition:
        hash.sha256(0, filesize) ==
        "b799d14b9a3db986f31c87a3391c784aaf20cca15740edae3b95f5976a4f25c5"
}
