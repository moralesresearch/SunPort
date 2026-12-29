#!/bin/bash
# This file and its contents are supplied under the terms of the Common
# Development and Distribution License ("CDDL"), version 1.0. You may only use
# this file in accordance with the terms of version 1.0 of the CDDL. A full
# copy is in the LICENSE file that comes with this source.
#
# Copyright 2026 Abdon Morales
# SPDX-License-Identifier: CDDL-1.0

# Runs one PKGBUILD's functions on illumos: a small stand-in for makepkg.
#   run-recipe.sh PHASE RECIPE_DIR SRCDIR PKGDIR
# PHASE: info | sources | prepare | build | check | package
phase=$1 startdir=$2 srcdir=$3 pkgdir=$4
[ -f "$SUNPORT_ENV" ] && . "$SUNPORT_ENV"
cd "$startdir" || exit 2
. ./PKGBUILD || exit 2
# The sum in the way the recipe gives it: SHA-256, or SHA-512 (128 digits).
sums() {
    local n=256; [ ${#2} = 128 ] && n=512
    if command -v digest >/dev/null; then digest -a sha$n "$1"; else sha${n}sum "$1" | cut -d' ' -f1; fi
}

case $phase in
info)
    # A split recipe keeps some of its dependencies in its package functions.
    if [ ${#pkgname[@]} -gt 1 ]; then
        for p in "${pkgname[@]}"; do
            d=$(sed -n "/^package_$p()/,/^}/p" PKGBUILD | sed -n '/ depends=(/,/)/p')
            all+=" $(depends=(); eval "$d" 2>/dev/null; echo "${depends[*]}")"
        done
        depends=($all)
        for p in "${pkgname[@]}"; do depends=(${depends[@]/#$p=*/}); done
        pkgdesc=$(sed -n '/^package_/,/^}/s/^ *pkgdesc="\(.*\)"$/\1/p' PKGBUILD | head -1)
    fi
    echo "pkgver=$pkgver"
    echo "pkgrel=$pkgrel"
    echo "rundepends=${depends[*]}"
    echo "depends=${depends[*]} ${makedepends[*]}"
    echo "pkgdesc=$pkgdesc"
    echo "url=$url"
    echo "license=${license[*]}"
    exit ;;
sources)
    mkdir -p "$srcdir" "$DISTDIR"
    # Each kind of sum given covers every source; other kinds are not known here.
    for k in ck md5 sha1 sha224 sha384 b2; do
        a=${k}sums; [ -z "${!a}" ] || { echo "sunport: only SHA-256 and SHA-512 are checked, not $a"; exit 3; }
    done
    for n in ${#sha256sums[@]} ${#sha512sums[@]}; do
        [ $n = 0 ] || [ $n = ${#source[@]} ] || { echo "sunport: $n checksums for ${#source[@]} sources"; exit 3; }
    done
    i=0
    for s in "${source[@]}"; do
        want="${sha256sums[$i]} ${sha512sums[$i]}"; i=$((i + 1))
        name=${s##*/}; url=$s
        case $s in *::*) name=${s%%::*}; url=${s#*::} ;; esac
        case $url in
        git+*)
            url=${url#git+}; ref=${url##*#}; url=${url%%#*}
            name=${s%%::*}; [ "$name" = "$s" ] && { name=${url##*/}; name=${name%.git}; }
            [ -d "$DISTDIR/$name.git" ] ||
                git clone -q --mirror "$url" "$DISTDIR/$name.git" || exit 3
            git clone -q "$DISTDIR/$name.git" "$srcdir/$name" || exit 3
            git -C "$srcdir/$name" checkout -q "${ref#*=}" || exit 3
            continue ;;
        *://*)
            f=$DISTDIR/$name
            [ -s "$f" ] || { curl -fsSL --retry 3 -o "$f.part" "$url" && mv "$f.part" "$f"; } || exit 3 ;;
        *) f=$startdir/$name ;;
        esac
        [ -f "$f" ] || { echo "sunport: no such file: $name"; exit 3; }
        # Every sum given must be right, and there must be one, or SKIP.
        [ "$want" != " " ] || { echo "sunport: no checksum: $name"; exit 3; }
        for w in $want; do
            [ "$w" = SKIP ] || [ "$(sums "$f" "$w")" = "$w" ] || { echo "sunport: checksum mismatch: $name"; exit 3; }
        done
        ln -sf "$f" "$srcdir/$name"
        case $name in
        *.tar.*|*.tgz) (cd "$srcdir" && tar -xf "$name") || exit 3 ;;
        esac
    done
    exit ;;
esac

cd "$srcdir" || exit 2
if [ "$phase" = package ]; then
    # As makepkg does: every part of a split recipe (into one package here),
    # then no libtool .la files, which name libraries at their build-time place.
    if [ ${#pkgname[@]} -gt 1 ]; then fns=("${pkgname[@]/#/package_}"); else fns=(package); fi
    for f in "${fns[@]}"; do
        (set -e -x; cd "$srcdir"; "$f")
        rc=$?; [ $rc = 0 ] || exit $rc   # not "|| exit": that would turn set -e off
    done
    case " ${options[*]} " in
    *" libtool "*) ;;
    *) find "$pkgdir" -name '*.la' -type f -exec rm -f {} + ;;
    esac
    [ -n "$(find "$pkgdir" -type f -o -type l | head -1)" ] || { echo "sunport: the package is empty"; exit 4; }
    exit 0
fi
declare -F "$phase" >/dev/null || exit 0
set -e -x
"$phase"
