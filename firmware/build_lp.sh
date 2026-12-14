#!/bin/bash
# Build the low-power steps as separate images (docs/POWER.md).
#   ./build_lp.sh            # lp=0..5 -> bin/lp/edgeguard_lp<N>.bin
#   ./build_lp.sh 5 uart     # one step with the UART log -> edgeguard_lp5_uart.bin
# A clean build each time: the SDK does not rebuild when only CFLAGS change.
set -e
cd "$(dirname "$0")"
mkdir -p bin/lp
steps=${1:-"0 1 2 3 4 5"}
uart=0; suffix=""
[ "$2" = "uart" ] && { uart=1; suffix="_uart"; }
for n in $steps; do
  make clean >/dev/null 2>&1 || true
  make all board=EVBTINY lp=$n lp_uart=$uart > bin/lp/build_lp$n$suffix.log 2>&1 \
    || { echo "lp=$n FAILED, see bin/lp/build_lp$n$suffix.log"; exit 1; }
  cp build/edgeguard_flash_copy.bin bin/lp/edgeguard_lp$n$suffix.bin
  end=$(riscv32-corev-elf-nm build/edgeguard/edgeguard | awk '/ __sram_user_start$/{print $1}')
  cuts=$(( (0x$end - 0x10000000) / 4096 + 1 ))
  echo "lp=$n$suffix: $(tail -1 bin/lp/build_lp$n$suffix.log | awk '{print "text="$1" bss="$3}') sram_cuts=$cuts/32 -> bin/lp/edgeguard_lp$n$suffix.bin"
done
