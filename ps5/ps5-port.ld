/*
 * eow-ps5-recomp — PS5 PIE linker script for PPSA99203.
 * Preserves EoWRecomp ELF registration sections (hle_impls, resets, services)
 * alongside template sections under --gc-sections.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

INCLUDE ps5-pie.ld

SECTIONS {
    port_ovr : {
        PROVIDE_HIDDEN(__start_port_ovr = .);
        KEEP(*(port_ovr .port_ovr))
        PROVIDE_HIDDEN(__stop_port_ovr = .);
    } : data

    port_obs : {
        PROVIDE_HIDDEN(__start_port_obs = .);
        KEEP(*(port_obs .port_obs))
        PROVIDE_HIDDEN(__stop_port_obs = .);
    } : data

    hle_impls : {
        PROVIDE_HIDDEN(__start_hle_impls = .);
        KEEP(*(.hle$a))
        KEEP(*(hle_impls .hle$m))
        KEEP(*(.hle$z))
        PROVIDE_HIDDEN(__stop_hle_impls = .);
    } : data

    resets : {
        PROVIDE_HIDDEN(__start_resets = .);
        KEEP(*(.rst$a))
        KEEP(*(resets .rst$m))
        KEEP(*(.rst$z))
        PROVIDE_HIDDEN(__stop_resets = .);
    } : data

    services : {
        PROVIDE_HIDDEN(__start_services = .);
        KEEP(*(.svc$a))
        KEEP(*(services .svc$m))
        KEEP(*(.svc$z))
        PROVIDE_HIDDEN(__stop_services = .);
    } : data
} INSERT AFTER .data;

PROVIDE(__eh_frame_start = ADDR(.eh_frame));
PROVIDE(__eh_frame_end = ADDR(.eh_frame) + SIZEOF(.eh_frame));
PROVIDE(__eh_frame_hdr_start = ADDR(.eh_frame_hdr));
PROVIDE(__eh_frame_hdr_end = ADDR(.eh_frame_hdr) + SIZEOF(.eh_frame_hdr));
PROVIDE(__port_guest_va_limit = 0x8000000000);
