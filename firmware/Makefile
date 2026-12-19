# EdgeGuard firmware — build with the ColibryNPU SDK runtime.
#
#   make all board=EVBTINY                         # full pipeline (EG_MODE_RUN)
#   make all board=EVBTINY mode=stream             # camera streaming only
#   make all board=EVBTINY mode=calibrate          # one-frame NNPA dump
#   make all board=EVBTINY mode=bgtest             # eg_bg.c unit test on the board CPU
#   make nnpa bitstream=path/to/detector.nnpa      # program model in flash (0x20000)
#   make all board=EVBTINY lp=5                    # low-power build (lp=1..5 = steps, docs/power.md)
#   make all board=EVBTINY lp=5 lp_uart=1          # same logic with the UART log (bench check)
#   make test                                      # host unit tests (no board)
#
# Set COLIBRY_SDK_PATH if the SDK is not at ~/colibryNPU_SDK.

board ?= EVBTINY
mode ?= run
# lp: low-power step 0..5 (app_config.h, docs/power.md)
# lp_uart=1: keep the UART log in an lp build (bench logic check)
lp ?= 0
lp_uart ?= 0
# active_fps=N: frame rate of lp>=4 builds while someone is in view (default 4, app_config.h)
active_fps ?=
# fast=1 (lp>=4): idle 3 fps, active 15 fps, relaxed tracking right after a wake
# (EG_LP_FAST, app_config.h); fast_score=S overrides its score threshold (default 0.40)
fast ?= 0
fast_score ?=
# idle_fps=N: frame rate of lp>=4 builds while nobody is in view (default 1)
idle_fps ?=
# fps=N: camera frame rate at boot (lp<4 builds, default 8)
fps ?=
# hfclk=N: core/NNPA clock in MHz (default 40); apb_div=N; vdd=V: core supply (default 0.80)
hfclk ?=
apb_div ?=
vdd ?=
ifneq ($(lp),0)
ifeq ($(lp_uart),0)
uart_printf = 0
endif
endif
uart_printf ?= 1

# SDK: $COLIBRY_SDK_PATH, else ~/colibryNPU_SDK, else colibryNPU_SDK next to the project folder
COLIBRY_SDK_PATH ?= $(firstword $(patsubst %/riscv_runtime,%,$(wildcard $(HOME)/colibryNPU_SDK/riscv_runtime $(abspath $(CURDIR)/../..)/colibryNPU_SDK/riscv_runtime)) $(HOME)/colibryNPU_SDK)

APP = edgeguard
APP_SRCS = ./main.c ./edgeguard_postproc.c ./eg_bg.c

CFLAGS = -O2 -I$(CURDIR)
CFLAGS += -DBLE_DEMO_VERSION
CFLAGS += -DEG_LOW_POWER=$(lp) -DEG_LP_UART=$(lp_uart) -DEG_LP_FAST=$(fast)
ifneq ($(fast_score),)
CFLAGS += -DEG_LP_FAST_SCORE=$(fast_score)f
endif
ifneq ($(active_fps),)
CFLAGS += -DEG_LP_ACTIVE_FPS=$(active_fps)
endif
ifneq ($(idle_fps),)
CFLAGS += -DEG_LP_IDLE_FPS=$(idle_fps)
endif
ifneq ($(fps),)
CFLAGS += -DEG_VIDEO_FPS=$(fps)
endif
ifneq ($(hfclk),)
CFLAGS += -DEG_HFCLK_FREQUENCY_MHZ=$(hfclk)
endif
ifneq ($(apb_div),)
CFLAGS += -DEG_APB_CLK_DIV=$(apb_div)
endif
ifneq ($(vdd),)
CFLAGS += -DEG_CHIP_VDD_VOLTAGE=$(vdd)
endif

ifeq ($(mode),bgtest)
# Background-model unit test on the board's CPU (prints EG_BGTEST PASSED/FAILED)
APP_SRCS = ./test/bg_board_main.c ./test/test_bg.c ./eg_bg.c
CFLAGS += -DEG_BG_ON_BOARD -I$(CURDIR)/test
else ifeq ($(mode),stream)
CFLAGS += -DEG_MODE=EG_MODE_STREAM_ONLY
else ifeq ($(mode),calibrate)
CFLAGS += -DEG_MODE=EG_MODE_CALIBRATE
else
CFLAGS += -DEG_MODE=EG_MODE_RUN
endif

ifneq ($(MAKECMDGOALS),test)
ifeq ($(wildcard ${COLIBRY_SDK_PATH}/riscv_runtime/runtime.mk),)
$(error ColibryNPU SDK not found in ${COLIBRY_SDK_PATH}. Run: export COLIBRY_SDK_PATH=/path/to/colibryNPU_SDK)
endif
include ${COLIBRY_SDK_PATH}/components_drivers/BOARDS/colibry_board.mk
# The SDK's colibry_board.mk lists LIS2DW12/lis2dw12.c but the SDK ships lis2dw12.cpp.
# Use whichever exists, without editing the SDK.
ifeq ($(wildcard ${COLIBRY_SDK_PATH}/components_drivers/LIS2DW12/lis2dw12.c),)
APP_SRCS := $(subst lis2dw12.c,lis2dw12.cpp,$(APP_SRCS))
endif
include ${COLIBRY_SDK_PATH}/riscv_runtime/runtime.mk
endif

custom:

.PHONY: test
test:
	cc -O2 -Wall -Wextra -Werror -I. edgeguard_postproc.c test/test_postproc.c -lm -o test/test_postproc
	./test/test_postproc
	cc -O2 -Wall -Wextra -Werror -I. -Itest eg_bg.c test/test_bg.c -o test/test_bg
	./test/test_bg
	cc -O2 -Wall -Wextra -Werror -I. test/eval_detect.c edgeguard_postproc.c -lm -o test/eval_detect
