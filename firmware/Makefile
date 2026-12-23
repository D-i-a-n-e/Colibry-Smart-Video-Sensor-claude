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
#   make check_model                               # model_params.h belongs to the model's .nnpa
#
# Set COLIBRY_SDK_PATH if the SDK is not at ~/colibryNPU_SDK.

board ?= EVBTINY
mode ?= run
# lp: low-power step 0..5 (app_config.h, docs/power.md)
# lp_uart=1: keep the UART log in an lp build (bench logic check)
lp ?= 0
lp_uart ?= 0
# fps=N: camera frame rate, all the time (default 15, app_config.h)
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
CFLAGS += -DEG_LOW_POWER=$(lp) -DEG_LP_UART=$(lp_uart)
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

# Model check. model_params.h holds the output quantization of one bitstream and
# its md5 (training/gen_model_params.py --nnpa). "make all" stops if that file has
# changed since, and "make nnpa" refuses to flash another bitstream, so the
# firmware never decodes a model with the scale of another one. force_model=1
# skips the check (e.g. to flash a bitstream under test).
MODEL_NNPA := $(shell sed -n 's/^\#define EG_MODEL_NNPA *"\([^"]*\)".*/\1/p' model_params.h)
MODEL_MD5  := $(shell sed -n 's/^\#define EG_MODEL_NNPA_MD5 *"\([0-9a-f]*\)".*/\1/p' model_params.h)
force_model ?= 0
md5_of = $(firstword $(shell (md5sum "$(1)" 2>/dev/null || md5 -r "$(1)") 2>/dev/null))

.PHONY: check_model check_bitstream
check_model:
ifeq ($(MODEL_MD5),)
	@echo "check_model: model_params.h names no bitstream (regenerate it with training/gen_model_params.py --nnpa)"
else ifeq ($(force_model),1)
	@echo "check_model: skipped (force_model=1)"
else
	@test "$(call md5_of,../$(MODEL_NNPA))" = "$(MODEL_MD5)" \
	  || { echo "check_model: FAILED: ../$(MODEL_NNPA) is not the bitstream of model_params.h (md5 $(MODEL_MD5)); regenerate model_params.h with training/gen_model_params.py, or force_model=1"; exit 1; }
	@echo "check_model: OK, model_params.h belongs to ../$(MODEL_NNPA) (md5 $(MODEL_MD5))"
endif

check_bitstream:
ifneq ($(force_model),1)
ifneq ($(MODEL_MD5),)
	@test "$(call md5_of,$(bitstream))" = "$(MODEL_MD5)" \
	  || { echo "check_model: FAILED: $(bitstream) is not the model this firmware is built for ($(MODEL_NNPA), md5 $(MODEL_MD5)); regenerate model_params.h and rebuild, or force_model=1"; exit 1; }
	@echo "check_model: OK, $(bitstream) is the model of model_params.h"
endif
endif

ifeq ($(filter test check_model,$(MAKECMDGOALS)),)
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
all: check_model
nnpa: check_bitstream
endif

custom:

.PHONY: test
test:
	cc -O2 -Wall -Wextra -Werror -I. edgeguard_postproc.c test/test_postproc.c -lm -o test/test_postproc
	./test/test_postproc
	cc -O2 -Wall -Wextra -Werror -I. -Itest eg_bg.c test/test_bg.c -o test/test_bg
	./test/test_bg
	cc -O2 -Wall -Wextra -Werror -I. test/eval_detect.c edgeguard_postproc.c -lm -o test/eval_detect
