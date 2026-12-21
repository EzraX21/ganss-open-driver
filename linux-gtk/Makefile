# GS3108T-PRO Linux 原生工具（GTK4 GUI + CLI）
#
# 依赖：gtk4、libadwaita-1、gdk-pixbuf-2.0（用 pkg-config 取编译参数）
# 用法：
#   make            # 生成 ganss-open-driver-gtk 与 ganss-open-driver-cli
#   make cli        # 只生成命令行版本
#   sudo make install

PKGS = gtk4 libadwaita-1 gdk-pixbuf-2.0
CFLAGS += -O2 -Wall -Wextra -std=c11 -D_GNU_SOURCE
CFLAGS += $(shell pkg-config --cflags $(PKGS))
LDLIBS = $(shell pkg-config --libs $(PKGS)) -lm

PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
APPDIR ?= $(PREFIX)/share/applications

LIB_SRC = src/protocol.c src/profiles.c src/hid.c src/image.c src/upload.c src/lighting.c
HDR = src/ganss_open_driver.h src/ganss_open_driver_internal.h

GUI = ganss-open-driver-gtk
CLI = ganss-open-driver-cli

all: $(GUI) $(CLI)

$(GUI): src/main.c $(LIB_SRC) $(HDR)
	$(CC) $(CFLAGS) -o $@ $^ $(LDLIBS)

$(CLI): src/cli.c $(LIB_SRC) $(HDR)
	$(CC) $(CFLAGS) -o $@ $^ $(LDLIBS)

cli: $(CLI)

install: all
	install -Dm755 $(GUI) $(DESTDIR)$(BINDIR)/$(GUI)
	install -Dm755 $(CLI) $(DESTDIR)$(BINDIR)/$(CLI)
	install -Dm644 data/io.github.ganss_open_driver.GanssOpenDriver.desktop \
		$(DESTDIR)$(APPDIR)/io.github.ganss_open_driver.GanssOpenDriver.desktop

clean:
	rm -f $(GUI) $(CLI)

.PHONY: all cli install clean
