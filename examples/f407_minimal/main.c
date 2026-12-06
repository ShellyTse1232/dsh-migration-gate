/* main.c —— STM32F407 最小固件
 *
 * 做的事：把时钟配成本仓库案例 B 声明的那个配置（HSE 8MHz → PLL M=8/N=336/P=2/Q=7
 * → SYSCLK 168MHz，APB1 /4 = 42MHz，APB2 /2 = 84MHz），然后点亮 GPIOD 的 LED 并
 * 空转。写这些寄存器不是为了炫技，而是让"约束文件里写的时钟树"和"固件里真的配的
 * 时钟树"是同一件事——否则体积门禁测的是一份和案例无关的固件。
 *
 * 目标板按 STM32F407VGT6（LQFP100）写，LED 用 PD12（F4Discovery 的绿灯），
 * 换板只需要改 LED 的端口。
 */
#include <stdint.h>

#define REG(addr) (*(volatile uint32_t *)(addr))

#define RCC_BASE        0x40023800UL
#define RCC_CR          REG(RCC_BASE + 0x00)
#define RCC_PLLCFGR     REG(RCC_BASE + 0x04)
#define RCC_CFGR        REG(RCC_BASE + 0x08)
#define RCC_AHB1ENR     REG(RCC_BASE + 0x30)

#define FLASH_ACR       REG(0x40023C00UL)

#define GPIOD_MODER     REG(0x40020C00UL)
#define GPIOD_ODR       REG(0x40020C14UL)

#define RCC_CR_HSEON    (1UL << 16)
#define RCC_CR_HSERDY   (1UL << 17)
#define RCC_CR_PLLON    (1UL << 24)
#define RCC_CR_PLLRDY   (1UL << 25)
#define RCC_CFGR_SW_PLL (2UL << 0)

static void wait_bits(volatile uint32_t *reg, uint32_t mask) {
    while ((*reg & mask) != mask) {
        __asm volatile("nop");
    }
}

static void clock_init(void) {
    /* 1 等 HSE（板载 8MHz 晶振取自 hardware/easyduino 的 Y1） */
    RCC_CR |= RCC_CR_HSEON;
    wait_bits(&RCC_CR, RCC_CR_HSERDY);

    /* 2 配 PLL：M=8 → VCO 输入 1MHz；N=336 → VCO 输出 336MHz；P=2 → 168MHz；Q=7 → 48MHz */
    RCC_PLLCFGR = (8UL << 0)          /* PLLM  */
                | (336UL << 6)        /* PLLN  */
                | (0UL << 16)         /* PLLP = 2 */
                | (1UL << 22)         /* PLLSRC = HSE */
                | (7UL << 24);        /* PLLQ  */

    /* 3 Flash 等待周期：168MHz / 3.3V 对应 5 WS */
    FLASH_ACR = (FLASH_ACR & ~0xFUL) | 5UL | (1UL << 8) | (1UL << 9) | (1UL << 10);

    /* 4 总线分频：AHB /1、APB1 /4、APB2 /2（与 constraints.json 一致） */
    uint32_t cfgr = RCC_CFGR;
    cfgr &= ~(0xFUL << 4);  cfgr |= (0UL << 4);   /* HPRE  = /1 */
    cfgr &= ~(0x7UL << 10); cfgr |= (5UL << 10);  /* PPRE1 = /4 */
    cfgr &= ~(0x7UL << 13); cfgr |= (4UL << 13);  /* PPRE2 = /2 */
    RCC_CFGR = cfgr;

    /* 5 开 PLL 并切过去 */
    RCC_CR |= RCC_CR_PLLON;
    wait_bits(&RCC_CR, RCC_CR_PLLRDY);
    RCC_CFGR = (RCC_CFGR & ~3UL) | RCC_CFGR_SW_PLL;
    while (((RCC_CFGR >> 2) & 3UL) != 2UL) {
        __asm volatile("nop");
    }
}

int main(void) {
    clock_init();

    RCC_AHB1ENR |= (1UL << 3);            /* GPIOD 时钟 */
    GPIOD_MODER &= ~(3UL << 24);          /* PD12 推挽输出 */
    GPIOD_MODER |=  (1UL << 24);

    volatile uint32_t counter = 0;
    for (;;) {
        counter++;
        if (counter & 0x80000UL) {
            GPIOD_ODR ^= (1UL << 12);
            counter = 0;
        }
    }
}
