# This file and its contents are supplied under the terms of the Common
# Development and Distribution License ("CDDL"), version 1.0. You may only use
# this file in accordance with the terms of version 1.0 of the CDDL. A full
# copy is in the LICENSE file that comes with this source.
#
# Copyright 2026 Abdon Morales
# SPDX-License-Identifier: CDDL-1.0
"""Each rule must match a sample of the message it is for: python3 test_rules.py"""
import re
from rules import RULES
S = {
 'implicit-dep': "g_module_open  util.o  (symbol belongs to implicit dependency /opt/local/lib/libgmodule-2.0.so.0)",
 'ld-gnu-flag-src': "ld: fatal: unrecognized option '--gc-sections'", 'undeclared': "error: 'ACCESSPERMS' undeclared (first use",
 'extensions': "error: 'M_PI' undeclared (first use",
 'sh-local': "./autogen.sh[30]: .[100]: local: not found [No such file", 'glib-gir': "Couldn't find include 'Gio-2.0.gir' (search",
 'am-nls': "error: undefined or overquoted macro: AM_NLS",
 'ld-as-needed': "ld: fatal: unrecognized option '--as-needed'",
 'ld-copy-dt-needed': "ld: fatal: unrecognized option '--copy-dt-needed-entries'",
 'ld-gnu-flag': "ld: fatal: unrecognized option '--no-undefined'",
 'libsocket': "Undefined\t\t\tfirst referenced\n symbol\nsocket      foo.o", 'libnsl': "Undefined  first referenced\ngethostbyname   foo.o",
 'libintl': "Undefined  first referenced\nbindtextdomain   foo.o", 'libm': "x.o: undefined reference to `floor'",
 'common': "ld: fatal: symbol 'x' is multiply-defined:", 'pic': "ld: fatal: relocations remain against allocatable but non-writable sections",
 'posix-pthread': "error: too many arguments to function 'getpwuid_r'", 'xopen-msg': "error: 'struct msghdr' has no member named 'msg_control'",
 'werror': "error: unused variable 'x' [-Werror=unused-variable]", 'implicit-int': "a.c:1: error: return type defaults to 'int' [-Wimplicit-int]",
 'incompat-ptr': "a.c:1: error: x [-Wincompatible-pointer-types]", 'proto': "a.c:1:2: error: implicit declaration of function 'strcasecmp'",
 'disable-option': "configure: error: -Bsymbolic requested but not supported by ld. Use --disable-Bsymbolic to disable",
 'parallel': "gmake: *** No rule to make target 'foo.h', needed by 'x'", 'xml-parser': "configure: error: XML::Parser perl module is required for intltool"}
for r in RULES:
    s = S[r['id']]
    assert re.search(r['re'], s, re.M) and re.search(r.get('ctx', ''), s), r['id']
    assert sum(k in r for k in ('recipe', 'env', 'dep', 'header', 'jobs', 'tree', 'undeclared')) == 1, r['id']
m = re.search(next(r['re'] for r in RULES if r['id'] == 'implicit-dep'), S['implicit-dep'])
assert m.group(1) == 'gmodule-2.0'
print(len(RULES), 'rules ok')
# relocate(), taken out of sunport.py because importing that starts it.
src = open(__file__.replace('test_rules', 'sunport')).read()
ns = {'re': re, 'PREFIX': re.search(r"^PREFIX.*?'([^']+)'", src, re.M)[1]}
exec(src[src.index('def relocate'):src.index('def base_env')], ns)
for a, b in {
    '#!/usr/bin/bash': '#!/usr/bin/bash', '/usr/bin/env python': '/usr/bin/env python', '/usr/bin/shotwell': '/opt/opensun/bin/shotwell',
    '/usr/bin/sh-foo': '/opt/opensun/bin/sh-foo', '/usr/bin/python3 -m x': '/opt/local/bin/python3.13 -m x', '/usr/bin/python': '/opt/local/bin/python3.13',
    '/usr/bin/python3.12': '/opt/local/bin/python3.12', '/usr/bin/python-foo': '/opt/opensun/bin/python-foo', '--prefix=/usr': '--prefix=/opt/opensun',
    '/usr/share/zoneinfo': '/usr/share/lib/zoneinfo', '/opt/local/usr': '/opt/local/usr', '$pkgdir/usr/share/x': '$pkgdir/opt/opensun/share/x',
}.items():
    assert ns['relocate'](a) == b, (a, ns['relocate'](a), b)
print('prefix ok')
