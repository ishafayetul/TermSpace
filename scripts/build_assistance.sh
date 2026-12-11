#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
output=${1:-shell/assist.so}
temporary=$(mktemp -- "$output.XXXXXX")
trap 'rm -f -- "$temporary"' EXIT HUP INT TERM
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 \
    -fPIC -shared -Wl,-z,relro,-z,now -o "$temporary" shell/assist.c
chmod 755 "$temporary"
mv -f -- "$temporary" "$output"
