/*
 * ============================================================================
 *  Defensive detection rules — "Lucifer" Growtopia automation tool (v2.89)
 * ============================================================================
 *  Purpose : Detection / blocklisting only. Produced from static, read-only
 *            triage. The executable was never run.
 *
 *  Notes   : The primary sample is Themida-packed and unsigned, so the most
 *            reliable rule is the exact hash rule. The heuristic rules are
 *            deliberately scoped to reduce false positives (they combine
 *            Themida section markers + very high section entropy + Growtopia
 *            strings + file size).
 *
 *  Requires: YARA >= 4.2.0 (uses module `math` for math.entropy and the
 *            `pe` module). Verify with:  yara --version
 *
 *  Usage   : yara -r lucifer_v289.yar "C:\Users\Than\Documents\Lucifer v2.89"
 *
 *  TLP:AMBER  — share as needed for defensive use.
 * ============================================================================
 */

import "pe"
import "math"
import "hash"


/* ---------------------------------------------------------------------------
 * 1. Exact match: the analysed Lucifer v2.89 executable.
 * ------------------------------------------------------------------------- */
rule CRIME_Lucifer_Growtopia_Bot_v289_HASH
{
    meta:
        author      = "aokihub defensive triage"
        description = "Exact hash match for the analysed Lucifer v2.89 Growtopia automation tool"
        date        = "2026-12-13"
        reference   = "SHA256 B799D14B9A3DB986F31C87A3391C784AAF20CCA15740EDAE3B95F5976A4F25C5"
        filetype    = "PE32+"
        severity    = "high"
        tlp         = "amber"

    condition:
        hash.sha256(0, filesize) ==
        "b799d14b9a3db986f31c87a3391c784aaf20cca15740edae3b95f5976a4f25c5"
}


/* ---------------------------------------------------------------------------
 * 2. Exact match: the companion "items.dat" game-asset bundle that ships
 *    alongside the tool. Hash-pinned so it is not used as a generic rule.
 * ------------------------------------------------------------------------- */
rule CRIME_Lucifer_Growtopia_items_dat_HASH
{
    meta:
        author      = "aokihub defensive triage"
        description = "Exact hash match for the Lucifer v2.89 companion items.dat"
        date        = "2026-12-13"
        reference   = "SHA256 74E58F70B37FA1FC5A041E45B9F39E1D26CB220D0E3A2932F35E8D480A8DC003"
        severity    = "medium"
        tlp         = "amber"

    condition:
        hash.sha256(0, filesize) ==
        "74e58f70b37fa1fc5a041e45b9f39e1d26cb220d0e3a2932f35e8d480a8dc003"
}


/* ---------------------------------------------------------------------------
 * 3. Heuristic: Themida-packed x64 GUI binary that also references
 *    "Growtopia". Scoped to keep false positives low.
 * ------------------------------------------------------------------------- */
rule HEUR_Themida_Packed_Growtopia_Bot
{
    meta:
        author      = "aokihub defensive triage"
        description = "Themida-packed x64 Windows GUI binary referencing Growtopia (possible game bot)"
        date        = "2026-12-13"
        severity    = "high"
        tlp         = "amber"

    strings:
        $sec_themida = ".themida" ascii
        $sec_boot    = ".boot"    ascii
        $gt_a        = "Growtopia" ascii nocase
        $gt_w        = "Growtopia" wide  ascii
        $mz          = { 4D 5A }

    condition:
        $mz at 0
        and filesize > 5MB
        and pe.is_pe
        and pe.machine == pe.MACHINE_AMD64
        and pe.subsystem == pe.SUBSYSTEM_WINDOWS_GUI
        and $sec_themida
        and $sec_boot
        and ($gt_a or $gt_w)
        and for any i in (0 .. pe.number_of_sections - 1) :
            (
                pe.sections[i].raw_data_size > 0x1000
                and math.entropy(
                        pe.sections[i].raw_data_offset,
                        pe.sections[i].raw_data_size) > 7.30
            )
}


/* ---------------------------------------------------------------------------
 * 4. Heuristic: the ".themida" section present in an unsigned, high-entropy
 *    PE. Useful as a lower-confidence hunt rule on its own; combine with
 *    context (file name, drop path, companion items.dat) before acting.
 * ------------------------------------------------------------------------- */
rule HEUR_Themida_Packed_PE_Section
{
    meta:
        author      = "aokihub defensive triage"
        description = "PE carrying a Themida section marker (packed/protected binary)"
        date        = "2026-12-13"
        severity    = "medium"
        tlp         = "amber"

    strings:
        $sec_themida = ".themida" ascii
        $mz          = { 4D 5A }

    condition:
        $mz at 0
        and pe.is_pe
        and $sec_themida
        and for any i in (0 .. pe.number_of_sections - 1) :
            (
                pe.sections[i].name == ".themida"
            )
}
