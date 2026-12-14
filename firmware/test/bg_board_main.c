/*
 * Runs test/test_bg.c on the board (the VM has no host C compiler):
 *   make clean && make all board=EVBTINY mode=bgtest
 *   load build/edgeguard.bin to SRAM and read the UART:
 *   "EG_BGTEST PASSED" = eg_bg.c on the RISC-V gives exactly the numbers of
 *   tools/eg_bg.py (the replay tool).
 */
#include <stdio.h>
#include "chip.h"
#include "colibry_drivers.h"
#include "colibry_board.hpp"

int test_bg_run(void);

ColibryBoard colibryBoard;

irq_handler_t dma_irq_handler(void) { DMA_reg->dma_int_clear.word = DMA_reg->dma_int_status.word; }
irq_handler_t i2cm_irq_handler(void) {}
irq_handler_t nnpa_irq_handler(void) { NNPA_reg->nnpa_int_clear.word = NNPA_reg->nnpa_int_status.word; }
irq_handler_t port_irq_handler() {}

int main() {
  board_init_cfg_t c;
  int r;
  COLIBRY_DRIVERS_INIT();
  c.vdd_setting = 0.80;
  c.hfclk_freq_mhz = 40;
  c.apb_clk_fdiv = 2;
  c.nnpa_clk_fdiv = 1;
  c.spis_enable = 0;
  c.spim_rf_enable = 0;
  c.spim_acc_enable = 0;
  c.spis_dma_channel = 3;
  c.spim0_csn_margin = 300;
  colibryBoard.global_init(c);
  printf("EG_BGTEST start\n");
  printf_flush();
  r = test_bg_run();
  /* Repeat the verdict so it can be read after the boot (opening the UART
   * misses the first lines after PWR_OFF, which resets the FTDI too). */
  while (1) {
    if (r) r = test_bg_run();          /* failed: run again, so the FAIL lines repeat too */
    printf("EG_BGTEST %s\n", r ? "FAILED" : "PASSED");
    printf_flush();
    colibrySCU->delay_ms(2000);
  }
}
