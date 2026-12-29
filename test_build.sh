#!/bin/bash
# This file and its contents are supplied under the terms of the Common
# Development and Distribution License ("CDDL"), version 1.0. You may only use
# this file in accordance with the terms of version 1.0 of the CDDL. A full
# copy is in the LICENSE file that comes with this source.
#
# Copyright 2026 Abdon Morales
# SPDX-License-Identifier: CDDL-1.0

# Checks what gets rebuilt, with three toy packages (c needs b, b needs a, d
# stands alone). Runs on Linux too, as root: test_build.sh
set -e
here=$(cd "$(dirname "$0")" && pwd); t=$(mktemp -d); trap 'rm -rf "$t" "$here/.sunport-test.py" /opt/opensun/share/toy /opt/opensun/bin/toy /var/tmp/sunport/build/toy-*' EXIT
mkdir -p "$t"/{bin,recipes,ours}
for x in tar sed patch make; do command -v g$x >/dev/null || ln -s "$(command -v $x)" "$t/bin/g$x"; done
for x in pkgin pkg_info; do command -v $x >/dev/null || { printf '#!/bin/sh\nexit 0\n' > "$t/bin/$x"; chmod +x "$t/bin/$x"; }; done
export PATH="$t/bin:$PATH"
recipe() {
    mkdir -p "$t/recipes/$1"
    printf 'pkgname=%s\npkgver=1\npkgrel=1\npkgdesc=toy\nurl=x\nlicense=(MIT)\narch=(any)\ndepends=(%s)\nprepare() { mkdir -p "$srcdir/s"; echo one > "$srcdir/s/f"; }\npackage() { install -D "$srcdir/s/f" "$pkgdir/usr/share/toy/%s"; }\n' "$1" "$2" "$1" > "$t/recipes/$1/PKGBUILD"
}
recipe toy-a ''; recipe toy-b toy-a; recipe toy-c toy-b; recipe toy-d ''
expect() {  # what a run must build; the rest must come from the store
    python3 "$here/sunport.py" --recipes "$t/recipes" --ours "$t/ours" --out "$t/out" --store "$t/store" --cache toy-c toy-d > "$t/log" 2>&1 || { cat "$t/log"; exit 1; }
    got=$(python3 -c "import json;print(*[r['name'][-1] for r in json.load(open('$t/out/results.json')) if not r.get('cached') and r['status'] in ('untouched','auto','patched')])")
    [ "$got" = "$1" ] || { cat "$t/log"; echo "$2: built '$got', expected '$1'"; exit 1; }
    echo "ok: $2"
}
expect 'a b c d' 'first run builds everything, in order'
expect '' 'nothing changed, nothing built'
# The list of packages to review grows after toy-a was built; this run
# doesn't touch toy-a, so its stored build must be marked all the same.
sed "s/^SENSITIVE = {/&'toy-a': 'on the list now',/" "$here/sunport.py" > "$here/.sunport-test.py"
python3 "$here/.sunport-test.py" --recipes "$t/recipes" --ours "$t/ours" --out "$t/out" --store "$t/store" --cache toy-d > "$t/log" 2>&1 || { cat "$t/log"; exit 1; }
rm "$here/.sunport-test.py"
grep -q '"review": "on the list now"' "$t"/store/toy-a-*.json || { cat "$t/log"; echo 'a stored package missed its review mark'; exit 1; }
echo 'ok: a stored package gets its review mark'
sed -i 's/pkgrel=1/pkgrel=2/' "$t/recipes/toy-b/PKGBUILD"
expect 'b c' 'a changed package and what needs it'
mkdir -p "$t/ours/toy-a/patches"; printf '# file: f\ns/one/two/\n' > "$t/ours/toy-a/patches/1.sed"
expect 'a b c' 'a new patch'
[ "$(tar xzOf "$t"/store/toy-a-*.tgz ./opt/opensun/share/toy/toy-a)" = two ] || { echo 'patch not in the package'; exit 1; }
mkdir -p "$t/ours/toy-d"; sed 's/pkgver=1/pkgver=2/' "$t/recipes/toy-d/PKGBUILD" > "$t/ours/toy-d/PKGBUILD"
expect 'd' 'our recipe replaces the imported one'
printf 'package() { false; }\n' >> "$t/recipes/toy-a/PKGBUILD"
expect 'b c' 'what needs a broken package is tried without it'
python3 - "$t/store/index.json" <<'P'
import json, sys
names = [p['name'] for p in json.load(open(sys.argv[1]))]
assert names == ['toy-d'], names
print('ok: only complete packages are handed over')
P
# Tests that ask a question, or never end, must not hold up the build.
suite() {
    recipe toy-t ''; printf '%s\n' 'prepare() { mkdir -p "$srcdir/s"; echo one > "$srcdir/s/f"; cp "$startdir/mk" "$srcdir/s/Makefile"; }' >> "$t/recipes/toy-t/PKGBUILD"
    printf 'check:\n\t%s\n' "$1" > "$t/recipes/toy-t/mk"
    timeout 60 python3 "$here/sunport.py" --recipes "$t/recipes" --ours "$t/ours" --out "$t/out" --store "$t/store" --tests --test-limit 5 toy-t > "$t/log" 2>&1 < <(exec sleep 20) || { cat "$t/log"; echo "$2: stuck"; exit 1; }
    grep -q "tests: $3" "$t/log" || { cat "$t/log"; echo "$2: expected $3"; exit 1; }
    echo "ok: $2"; }
printf '#!/usr/bin/bash\n. /usr/share/toy/x\n/usr/bin/toy; /usr/bin/python3 x\n' > "$t/recipes/toy-d/script"; rm -r "$t/ours/toy-d"
sed -i "s/^prepare/source=(script)\nsha512sums=(SUM)\n&/; s/^package() {/& install -Dm755 \"\$srcdir\/script\" \"\$pkgdir\/usr\/bin\/toy\";/" "$t/recipes/toy-d/PKGBUILD"
sed -i "s/(SUM)/($(sha512sum < "$t/recipes/toy-d/script" | cut -d' ' -f1))/" "$t/recipes/toy-d/PKGBUILD"
mkdir -p "$t/ours/toy-d/patches"; printf '# file: script\n$s/x$/y/\n' > "$t/ours/toy-d/patches/1.sed"
expect 'd' 'a recipe with its own script, patched'
grep -q '/python3 x$' "$t/recipes/toy-d/script" || { echo 'the patch changed the recipe itself'; exit 1; }
[ "$(tar xzOf "$t"/store/toy-d-*.tgz ./opt/opensun/bin/toy)" = "#!/usr/bin/bash
. /opt/opensun/share/toy/x
/opt/opensun/bin/toy; /opt/local/bin/python3.13 y" ] || { echo 'the script still names /usr'; exit 1; }
suite 'echo PASS: a; read x || echo PASS: b' 'a test that waits for a key press goes on' '2 passed, 0 failed'
suite 'echo PASS: a; sleep 77' 'a test that never ends is stopped' '1 passed, 0 failed, then hung'
! pgrep -xf 'sleep 77' >/dev/null || { echo 'the stopped test still runs'; exit 1; }
sed -i 's/^sha512sums=.*/&\nsha256sums=(0000)/' "$t/recipes/toy-d/PKGBUILD"
python3 "$here/sunport.py" --recipes "$t/recipes" --ours "$t/ours" --out "$t/out" --store "$t/store" toy-d > "$t/log" 2>&1 || :
grep -q 'checksum mismatch: script' "$t"/out/logs/toy-d.1.log || { cat "$t/log"; echo 'one wrong checksum of two was accepted'; exit 1; }
echo 'ok: every checksum counts'
