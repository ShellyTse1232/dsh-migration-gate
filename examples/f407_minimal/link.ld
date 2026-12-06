/* link.ld —— STM32F407VGT6 最小链接脚本
 *
 * FLASH 1MB @0x08000000，RAM 128KB @0x20000000（SRAM1 112KB + SRAM2 16KB 连续映射）。
 * 末尾预留 0x400 栈 + 0x800 堆，这样 fw_size 能把它们当成 ._user_heap_stack 段测出来。
 */
ENTRY(Reset_Handler)

MEMORY
{
    FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = 1024K
    RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 128K
}

_estack = ORIGIN(RAM) + LENGTH(RAM);

SECTIONS
{
    .isr_vector : {
        KEEP(*(.isr_vector))
    } > FLASH

    .text : {
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > FLASH

    _sidata = LOADADDR(.data);

    .data : {
        . = ALIGN(4);
        _sdata = .;
        *(.data*)
        . = ALIGN(4);
        _edata = .;
    } > RAM AT > FLASH

    .bss : {
        . = ALIGN(4);
        _sbss = .;
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } > RAM

    ._user_heap_stack : {
        . = ALIGN(8);
        . = . + 0x400;   /* 栈 */
        . = . + 0x800;   /* 堆 */
        . = ALIGN(8);
    } > RAM
}
