# Build Windows natif avec MinGW-w64 (MSYS2 UCRT64).
# Depuis le terminal "MSYS2 UCRT64" :  make
# Depuis PowerShell / cmd, utiliser plutot build.bat.

CC      = gcc
CFLAGS ?= -std=gnu11 -Wall -Wextra -O2
LDFLAGS ?= -static
LDLIBS  = -lwinhttp

SRC = $(wildcard src/*.c)
OBJ = $(SRC:.c=.o)
BIN = chat.exe

all: $(BIN)

$(BIN): $(OBJ)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(OBJ) $(LDLIBS)

src/%.o: src/%.c src/*.h
	$(CC) $(CFLAGS) -c $< -o $@

clean:
	rm -f $(OBJ) $(BIN)

.PHONY: all clean
