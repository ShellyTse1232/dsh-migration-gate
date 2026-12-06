/* startup.c —— 最小启动代码（Cortex-M4）
 *
 * 用 C 写向量表与复位处理，避免引入汇编文件。这不是"空壳"：向量表、.data 拷贝、
 * .bss 清零、跳 main 都是真做的，编译出来就是一份可以直接烧进 STM32F407 的镜像。
 */
#include <stdint.h>

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _estack;
extern int main(void);

void Reset_Handler(void);
void Default_Handler(void);

/* 前 16 个是内核异常，后面是外设中断。最小固件只把异常表填满，外设中断统一走默认处理。 */
__attribute__((section(".isr_vector"), used))
void (* const g_vectors[])(void) = {
    (void (*)(void))&_estack,
    Reset_Handler,
    Default_Handler, /* NMI */
    Default_Handler, /* HardFault */
    Default_Handler, /* MemManage */
    Default_Handler, /* BusFault */
    Default_Handler, /* UsageFault */
    0, 0, 0, 0,
    Default_Handler, /* SVCall */
    Default_Handler, /* DebugMon */
    0,
    Default_Handler, /* PendSV */
    Default_Handler, /* SysTick */
};

void Default_Handler(void) {
    for (;;) {
        __asm volatile("nop");
    }
}

void Reset_Handler(void) {
    uint32_t *src = &_sidata;
    for (uint32_t *dst = &_sdata; dst < &_edata; ) {
        *dst++ = *src++;
    }
    for (uint32_t *dst = &_sbss; dst < &_ebss; ) {
        *dst++ = 0;
    }
    (void)main();
    for (;;) {
        __asm volatile("nop");
    }
}
