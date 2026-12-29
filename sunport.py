#!/usr/bin/env python3
# This file and its contents are supplied under the terms of the Common
# Development and Distribution License ("CDDL"), version 1.0. You may only use
# this file in accordance with the terms of version 1.0 of the CDDL. A full
# copy is in the LICENSE file that comes with this source.
#
# Copyright 2026 Abdon Morales
# SPDX-License-Identifier: CDDL-1.0
"""Port PKGBUILD packages to illumos: build, read the failure, apply a known
fix, start again from clean sources, until it builds or nothing matches.

  sunport.py --recipes DIR --out DIR [--ours DIR] [--store DIR] [--tests] [--cache] PACKAGE...

Writes OUT/results.json, OUT/report.md, OUT/logs/PKG.N.log and, for every
package that needed a change, OUT/changes/PKG.diff with exactly what changed.
"""
import argparse, difflib, glob, hashlib, inspect, json, os, re, shutil, signal, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rules import RULES, HEADERS, HEADER_PKG, PC_PKG, UNDECLARED

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = '/opt/opensun'
WORK = '/var/tmp/sunport'
MAX_ATTEMPTS = 14
SENSITIVE = {  # reviewed by a person whatever happens
    'gnome-settings-daemon2': 'sets the clock through a system service', 'gutenprint': 'USB printing runs as root',
    'lightdm-gtk-greeter': 'password screen',
    'gnome-screensaver2': 'locks the screen, checks passwords', 'gnome-session2': 'power and login control',
    'gnome-power-manager2': 'power control', 'libgnome-keyring': 'stores passwords', 'gnome-vfs': 'network and TLS',
    'libsoup2': 'network and TLS', 'polkit': 'authorisation', 'gconf': 'polkit helper', 'hfsprogs': 'writes disks',
    'opensun-doas': 'administrator rights', 'pam': 'signing in', 'lightdm': 'signing in', 'gnome-keyring': 'stores passwords', 'polkit-gnome': 'password dialog',
    'gnome-control-center2': 'password dialog', 'chatserver': 'network login', 'gnome-panel2': 'polkit clock helper',
    'dbus-daemon': 'message bus, says who is calling', 'cups-pk-helper': 'changes printers as root', 'opensun-desktop': 'login settings'}


def sh(cmd, timeout=None, **kw):
    """Run to the end. Nobody is there to answer a question, so there is no
    input; at the time limit everything the command started is stopped."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors='replace', start_new_session=True, **kw)
    try:
        out = p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired as late:
        os.killpg(p.pid, signal.SIGKILL)
        try:
            late.output = p.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:   # something left the group and keeps the output open
            pass
        raise late
    except BaseException:   # Ctrl-C: do not leave a build running as root
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out)


def recipe(name):
    """Where a package's recipe is, or None: ours wins over the imported ones."""
    for d in (args.ours, args.recipes):
        if os.path.exists(f'{d}/{name}/PKGBUILD'):
            return f'{d}/{name}'


class Repo:
    """The prebuilt pkgsrc packages."""
    def __init__(self):
        self.names = {}
        for line in sh(['pkgin', 'avail']).stdout.splitlines():
            pkg = line.split()[0] if line.split() else ''
            m = re.match(r'(.+)-(\d[^-]*)$', pkg)
            if m:
                self.names[m.group(1)] = m.group(2)
        self.map = {}
        for line in open(os.path.join(HERE, 'pkgmap.tsv')):
            if line.strip() and line[0] != '#':
                f = line.rstrip('\n').split('\t')
                self.map[f[0]] = f[1].split()
        self.installed = set()

    def lookup(self, arch):
        """-> (kind, [pkgsrc names]); kind: pkgsrc, base, linux, missing"""
        want = self.map.get(arch)
        if want and want[0] in ('base', 'linux', 'drop'):
            return want[0], []
        if want:
            missing = [w for w in want if w not in self.names]
            return ('missing', missing) if missing else ('pkgsrc', want)
        for c in (arch, re.sub(r'^lib(x\w+)$', lambda m: 'lib' + m.group(1).title(), arch)):
            if c in self.names:
                return 'pkgsrc', [c]
        return 'missing', [arch]

    def install(self, names):
        names = [n for n in names if n not in self.installed]
        if not names:
            return ''
        r = sh(['pkgin', '-y', 'install'] + names)
        self.installed.update(n for n in names if sh(['pkg_info', '-e', n]).returncode == 0)
        return r.stdout


def relocate(text):
    """Same recipe, own prefix: /usr belongs to the illumos base."""
    for a, b in (('/usr/share/zoneinfo', '/usr/share/lib/zoneinfo'), ('/usr/share/hwdata', '/opt/local/share/hwdata'),
                 ('/usr/share/gettext', '/opt/local/share/gettext'), ('/usr/share/aclocal', '/opt/local/share/aclocal'),
                 ('/usr/share/automake', '/opt/local/share/automake'), ('/usr/bin/perl', '/opt/local/bin/perl')):
        text = text.replace(a, b)
    text = re.sub(r'/usr/bin/python3?(?![\w.-])', '/opt/local/bin/python3.13', text)   # pkgsrc has no plain python3
    text = re.sub(r'/usr/bin/python(?=\d\.\d)', '/opt/local/bin/python', text)
    text = re.sub(r'(?<![\w./}\-])usr/(?=(?:lib|share|bin|include)\b)', PREFIX[1:] + '/', text)
    return re.sub(r'(?<!local)/usr(?=[/"\s]|$)(?!/bin/(?:true|false|env|sh|bash|ksh93|ksh|awk|sed)(?![\w.-]))(?!/xpg)(?!/share/lib/zoneinfo)', PREFIX, text, flags=re.M)


def base_env(jobs):
    L = f'-L{PREFIX}/lib -R{PREFIX}/lib -L/opt/local/lib -R/opt/local/lib'
    pc = f'{PREFIX}/lib/pkgconfig:{PREFIX}/share/pkgconfig:{PREFIX}/lib/nautilus2/pkgconfig:/opt/local/lib/pkgconfig:/opt/local/share/pkgconfig'
    return {
        'PATH': f'{WORK}/bin:{PREFIX}/bin:/opt/local/gcc13/bin:/opt/local/gnu/bin:/opt/local/bin:/opt/local/sbin:/usr/bin:/usr/sbin:/sbin',
        'CC': 'gcc', 'CXX': 'g++', 'CONFIG_SHELL': '/bin/bash', 'SHELL': '/bin/bash', 'MAKE': 'gmake',
        'CFLAGS': '-m64 -O2 -pipe', 'CXXFLAGS': '-m64 -O2 -pipe',
        'CPPFLAGS': f'-I{PREFIX}/include -I/opt/local/include', 'LDFLAGS': '-m64 ' + L, 'LIBS': '',
        'PKG_CONFIG_LIBDIR': pc, 'ACLOCAL_PATH': f'{PREFIX}/share/aclocal:/opt/local/share/aclocal',
        'XDG_DATA_DIRS': f'{PREFIX}/share:/opt/local/share', 'MAKEFLAGS': f'-j{jobs}',
        'LC_ALL': 'C', 'HOME': '/root', 'TERM': 'dumb'}


def rules_key(applied):
    ids = {a['rule'] for a in applied}
    return hashlib.sha256(repr([r for r in RULES if r['id'] in ids]).encode()).hexdigest()[:16]


class Port:
    def __init__(self, name, args, repo):
        self.name, self.args, self.repo = name, args, repo
        self.recipe = recipe(name)
        self.applied, self.recipe_subs, self.env_add, self.headers, self.serial, self.tree = [], [], {}, [], False, []
        self.secs = 0
        self.log = ''

    def say(self, what):
        print(f'{time.strftime("%H:%M:%S")} [{self.args.todo.index(self.name) + 1}/{len(self.args.todo)}] {self.name}: {what}', flush=True)

    def phase(self, name, timeout=None):
        env = dict(os.environ, **self.env, DISTDIR=WORK + '/dist', SUNPORT_ENV=WORK + '/env.sh')
        t = time.time()
        try:
            r = sh(['bash', HERE + '/run-recipe.sh', name, self.start, self.src, self.pkg], env=env, timeout=timeout or self.args.build_limit)
            rc, out = r.returncode, r.stdout
        except subprocess.TimeoutExpired as e:
            o = e.stdout or ''
            rc, out = 124, (o.decode(errors='replace') if isinstance(o, bytes) else o) + '\nsunport: timed out\n'
        self.secs += time.time() - t
        self.log += f'\n===== {name}\n' + out
        return rc, out

    def fresh(self):
        self.top = f'{WORK}/build/{self.name}'
        shutil.rmtree(self.top, ignore_errors=True)
        self.start, self.src, self.pkg = self.top + '/recipe', self.top + '/src', self.top + '/pkg'
        shutil.copytree(self.recipe, self.start)
        os.makedirs(self.pkg); os.makedirs(self.src)
        p = self.start + '/PKGBUILD'
        base = relocate(open(p).read())
        text = base
        for pat, rep in self.recipe_subs:
            text = re.sub(pat, rep, text, flags=re.M)
        self.env = base_env(1 if self.serial else os.cpu_count())
        for var, words in self.env_add.items():
            self.env[var] = (self.env[var] + ' ' + ' '.join(words)).strip()
            if var == 'LIBS':   # recipes that set LIBS themselves
                text = re.sub(r'(export LIBS=")', r'\1' + ' '.join(words) + ' ', text)
        for h in self.headers:
            self.env['CPPFLAGS'] += f' -include {h}'
        open(p, 'w').write(text)
        self.tree_diff = ''
        self.recipe_diff = ''.join(difflib.unified_diff(base.splitlines(1), text.splitlines(1),
                                   f'a/{self.name}/PKGBUILD', f'b/{self.name}/PKGBUILD'))

    def configlog(self):
        """A failed configure explains itself only in config.log."""
        for f in glob.glob(self.src + '/*/config.log'):
            t = open(f, errors='replace').read().split('## Cache variables')[0]
            self.log += '\n===== config.log\n' + t[-9000:]

    def own_files(self):
        """The recipe's own scripts, settings and small programs name /usr too."""
        for f in os.listdir(self.start):
            p = f'{self.src}/{f}'
            if f == 'PKGBUILD' or f.endswith(('.patch', '.diff')) or not os.path.isfile(p):
                continue
            old = open(p, encoding='utf-8', errors='surrogateescape', newline='').read()
            if '\0' in old:   # not text
                continue
            new = relocate(old)
            if new != old:
                mode = os.stat(p).st_mode
                os.remove(p)   # it can be a link to the recipe's file
                open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(new)
                os.chmod(p, mode)

    def edit_tree(self):
        """Rules that change the package's build files; the diff is kept."""
        self.tree_diff = ''
        for pat, rep in self.tree:
            for root, _, files in os.walk(self.src):
                for f in files:
                    if f != 'configure' and not re.search(r'(^Makefile\.(in|am)|\.mk|^configure\.(ac|in)|^meson\.build|^CMakeLists\.txt)$', f):
                        continue
                    p = os.path.join(root, f)
                    if os.path.islink(p):
                        continue
                    old = open(p, errors='surrogateescape').read()
                    new = re.sub(pat, rep, old)
                    if new != old:
                        st = os.stat(p)
                        open(p, 'w', errors='surrogateescape').write(new)
                        os.utime(p, (st.st_atime, st.st_mtime))   # or automake reruns itself
                        n = os.path.relpath(p, self.src)
                        self.tree_diff += ''.join(difflib.unified_diff(old.splitlines(1), new.splitlines(1), 'a/' + n, 'b/' + n, n=1))

    def patches(self):
        """Source patches kept in packages/PKG/patches/, applied after prepare():
        ordinary .patch files, or .sed scripts whose first line names the file."""
        done = []
        for f in sorted(glob.glob(f'{self.args.ours}/{self.name}/patches/*.sed')):
            target = re.match(r'# file: (\S+)', open(f).read()).group(1)
            for p in glob.glob(f'{self.src}/{target}') + glob.glob(f'{self.src}/*/{target}'):   # the recipe's own file, or the source's
                old = open(p, errors='surrogateescape').read()
                sh(['gsed', '-i', '-f', f, p])
                new = open(p, errors='surrogateescape').read()
                if new != old:
                    n = os.path.relpath(p, self.src)
                    self.tree_diff += ''.join(difflib.unified_diff(old.splitlines(1), new.splitlines(1), 'a/' + n, 'b/' + n))
                    done.append(os.path.basename(f))
                    break
            else:
                raise RuntimeError(f'{f} changes nothing')
        for f in sorted(glob.glob(f'{self.args.ours}/{self.name}/patches/*.patch')):
            for d in sorted(glob.glob(self.src + '/*/')):
                r = sh(['gpatch', '-p1', '--forward', '--dry-run', '-i', f], cwd=d)
                if r.returncode == 0:
                    sh(['gpatch', '-p1', '--forward', '-i', f], cwd=d)
                    done.append(os.path.basename(f))
                    break
            else:
                raise RuntimeError(f'{f} does not apply')
        return done

    def fix(self, out):
        """Pick the first rule that matches and has not been tried yet."""
        tail = '\n'.join(out.splitlines()[-400:])
        for r in RULES:
            if 'ctx' in r and not re.search(r['ctx'], tail):
                continue
            for m in re.finditer(r['re'], tail, re.M):
                g = [re.escape(x or '') for x in m.groups()]
                if 'recipe' in r:
                    act = (r['recipe'][0].replace('{0}', g[0] if g else ''), r['recipe'][1].replace('{0}', (m.group(1) or '') if g else ''))
                    if act in self.recipe_subs or not re.search(act[0], open(self.start + '/PKGBUILD').read(), re.M):
                        continue
                    self.recipe_subs.append(act); what = 'recipe: ' + act[0]
                elif 'tree' in r:
                    act = (r['tree'][0].replace('{0}', g[0]), r['tree'][1])
                    if act in self.tree:
                        continue
                    self.tree.append(act); what = 'build files: remove ' + m.group(1)
                elif 'undeclared' in r:
                    v = UNDECLARED[m.group(1)]
                    if v[0] == '=':
                        d = f'-D{m.group(1)}{v}'
                        if d in self.env_add.setdefault('CPPFLAGS', []):
                            continue
                        self.env_add['CPPFLAGS'].append(d); what = d
                    elif v in self.headers:
                        continue
                    else:
                        self.headers.append(v); what = f'include {v} for {m.group(1)}'
                elif 'env' in r:
                    var, words = r['env'][0], r['env'][1].replace('{0}', (m.group(1) or '') if m.groups() else '')
                    if words in self.env_add.setdefault(var, []):
                        continue
                    self.env_add[var].append(words); what = f'{var} += {words}'
                elif 'header' in r:
                    h = next(k for k, v in HEADERS.items() if m.group(1) in v.split())
                    if h in self.headers:
                        continue
                    self.headers.append(h); what = f'include {h} for {m.group(1)}()'
                elif 'dep' in r:
                    if set(r['dep']) <= self.repo.installed:
                        continue
                    if not self.dep(r['dep']):
                        continue
                    what = 'install ' + ' '.join(r['dep'])
                elif 'jobs' in r:
                    if self.serial:
                        continue
                    self.serial = True; what = 'one job'
                self.applied.append(dict(rule=r['id'], what=what, why=r['why'], review=r.get('review', False)))
                return True
        # a missing pkg-config module or header that some package provides
        for m in re.finditer(r"No package '([^']+)' found|Package '?([\w.+-]+)'?,? (?:required by|was not found|not found)|fatal error: ([\w/.+-]+): No such file", tail):
            mod, hdr = m.group(1) or m.group(2), m.group(3)
            cands = ([PC_PKG.get(mod, mod), mod, re.sub(r'-[\d.]+$', '', mod), 'lib' + mod] if mod else
                     [v for k, v in HEADER_PKG.items() if hdr.startswith(k)])
            for c in cands:
                if c in self.repo.names and c not in self.repo.installed and self.dep([c]):
                    self.applied.append(dict(rule='find-dep', what=f'install {c} for {mod or hdr}', why='missing dependency', review=False))
                    return True
        return False

    def dep(self, names):
        out = self.repo.install(names)
        self.log += '\n===== pkgin\n' + out[-1500:]
        return set(names) <= self.repo.installed

    def runtime(self, deps):
        """Run-time dependencies, by who provides them on illumos."""
        out = dict(ours=[], pkgsrc=[], base=[], missing=[])
        for d in dict.fromkeys(re.split('[<>=]', x)[0] for x in deps.split()):
            if recipe(d):
                out['ours'].append(d)
                continue
            kind, names = self.repo.lookup(d)
            if kind == 'pkgsrc':
                out['pkgsrc'] += [dict(name=n, version=self.repo.names[n]) for n in names]
            else:
                out['base' if kind == 'base' else 'missing'].append(d)
        return out

    def key(self):
        """Names this build: how we build, recipe, our patches and the builds it depends on."""
        h = hashlib.sha256(open(HERE + '/run-recipe.sh', 'rb').read() + ''.join(map(inspect.getsource, (relocate, base_env, Port.own_files))).encode())
        for f in sorted(glob.glob(self.recipe + '/*') + glob.glob(f'{self.args.ours}/{self.name}/patches/*')):
            if os.path.isfile(f):
                h.update(os.path.basename(f).encode() + open(f, 'rb').read())
        for d in sorted(self.ours):
            h.update((self.args.keys[d] if self.args.state.get(d) == 'ok' else 'without ' + d).encode())
        return h.hexdigest()[:16]

    def cached(self):
        """An unchanged package that built before is installed, not rebuilt."""
        c = f'{self.args.store}/{self.name}-{self.args.keys[self.name]}'
        if not self.args.cache or not os.path.exists(c + '.json'):
            return None
        if sh(f'gtar xzf {c}.tgz -C / --keep-directory-symlink', shell=True).returncode:
            return None
        r = json.load(open(c + '.json'))
        # A rule it was built with has changed, or a library it uses is gone.
        if r['rules_key'] != rules_key(r['rules']) or self.unresolved(r['elf'])[0] != r['unresolved']:
            return None
        if os.path.exists(c + '.diff'):
            shutil.copy(c + '.diff', f'{self.args.out}/changes/{self.name}.diff')
        self.refresh()
        self.args.state[self.name] = 'ok'
        return dict(r, cached=True)

    def store(self, res):
        c = f'{self.args.store}/{self.name}-{self.args.keys[self.name]}'
        for old in glob.glob(f'{self.args.store}/{self.name}-' + '?' * 16 + '.*'):
            os.remove(old)
        sh(f'gtar czf {c}.tgz -C {self.pkg} .', shell=True)
        d = f'{self.args.out}/changes/{self.name}.diff'
        if os.path.exists(d):
            shutil.copy(d, c + '.diff')
        json.dump(dict(res, rules_key=rules_key(res['rules']), key=self.args.keys[self.name]), open(c + '.json', 'w'), indent=1)

    def excerpt(self, out):
        lines = out.splitlines()
        pat = re.compile(r'\berror\b[: ]|ld: fatal|Undefined|undefined reference|No package|configure: error|cannot find|not found|No such file|failed|\*\*\* ')
        hits = [i for i, l in enumerate(lines) if pat.search(l) and 'checking' not in l]
        keep = sorted({j for i in hits[-12:] for j in range(max(0, i - 1), min(len(lines), i + 2))}) or range(max(0, len(lines) - 15), len(lines))
        return '\n'.join(lines[j][:300] for j in keep)

    def run(self):
        res = dict(name=self.name, attempts=0, status='', deps_missing=[], stand_ins=[], tests=None, linux_only=[])
        info = sh(['bash', HERE + '/run-recipe.sh', 'info', self.recipe, '/x', '/x']).stdout
        meta = dict(l.split('=', 1) for l in info.splitlines() if '=' in l)
        res['version'], res['meta'] = meta['pkgver'], {k: meta[k] for k in ('pkgrel', 'pkgdesc', 'url', 'license')}
        res['runtime'] = self.runtime(meta['rundepends'])
        self.ours = set()
        for d in dict.fromkeys(re.split('[<>=]', x)[0] for x in re.search(r'^depends=(.*)', info, re.M).group(1).split()):
            if recipe(d):
                self.ours.add(d)
            if self.args.state.get(d) == 'ok':
                continue
            if recipe(d):
                kind, names = self.repo.lookup(d)
                if kind == 'pkgsrc' and self.dep(names):
                    res['stand_ins'].append(d)
                else:
                    res['deps_missing'].append(d + ' (ours, not built)')
                continue
            kind, names = self.repo.lookup(d)
            if kind == 'linux':
                res['linux_only'].append(d)
            elif kind == 'missing' or (kind == 'pkgsrc' and not self.dep(names)):
                res['deps_missing'].append(d)
        self.args.keys[self.name] = self.key()
        hit = self.cached()
        if hit:
            return hit
        while res['attempts'] < MAX_ATTEMPTS:
            res['attempts'] += 1
            self.log = ''
            self.say(f"building, try {res['attempts']}")
            self.fresh()
            rc, out, patched = 0, '', []
            for ph in ('sources', 'prepare', 'build', 'package'):
                rc, out = self.phase(ph)
                if rc:
                    self.configlog()
                    break
                if ph == 'sources':
                    self.own_files()
                if ph == 'prepare':
                    self.edit_tree()
                    patched = self.patches()
            open(f"{self.args.out}/logs/{self.name}.{res['attempts']}.log", 'w').write(self.log)
            if rc == 0:
                break
            res['failed_in'] = ph
            if ph == 'sources' or not self.fix(out):
                break
        res['patches'], res['rules'] = patched, self.applied
        if rc:
            res['status'] = 'blocked' if any('ours' in d for d in res['deps_missing']) and ph == 'build' else 'failed'
            res['error'] = self.excerpt(out)
        else:
            res['status'] = 'patched' if patched else 'auto' if self.applied else 'untouched'
            self.install(res)
            if self.args.tests:
                self.say('running its tests')
                res['tests'] = self.tests()
        res['seconds'] = round(self.secs)
        res['review'] = SENSITIVE.get(self.name) or ('; '.join(a['rule'] for a in self.applied if a['review']) or None)
        self.changes()
        self.args.state[self.name] = 'ok' if rc == 0 else 'failed'
        if rc == 0:
            self.store(res)
            shutil.rmtree(self.top, ignore_errors=True)
        return res

    def changes(self):
        if not self.applied and not glob.glob(f'{self.args.ours}/{self.name}/patches/*'):
            return
        with open(f'{self.args.out}/changes/{self.name}.diff', 'w') as f:
            for a in self.applied:
                f.write(f"# {a['rule']}: {a['what']}  ({a['why']})\n")
            f.write(self.recipe_diff + self.tree_diff)
            for p in sorted(glob.glob(f'{self.args.ours}/{self.name}/patches/*.patch')):
                f.write(open(p).read())

    def refresh(self):
        """What install scripts do: GSettings and icon caches."""
        for c in (f'glib-compile-schemas {PREFIX}/share/glib-2.0/schemas', f'gtk-update-icon-cache -q {PREFIX}/share/icons/hicolor'):
            sh(c, shell=True, env=dict(os.environ, **base_env(1)))

    def install(self, res):
        """Merge into the system, then check every binary really loads."""
        sh(f'cd {self.pkg} && gtar cf - . | (cd / && gtar xf - --keep-directory-symlink)', shell=True)
        self.refresh()
        res['elf'] = []
        for root, _, files in os.walk(self.pkg):
            for f in files:
                p = os.path.join(root, f)
                if not os.path.islink(p) and open(p, 'rb').read(5) == b'\x7fELF\x02':
                    res['elf'].append('/' + os.path.relpath(p, self.pkg))
        res['elf'].sort()
        res['unresolved'], res['binaries'] = self.unresolved(res['elf'])

    def unresolved(self, elf):
        bad = [f'{p}: {l.strip()}' for p in elf for l in sh(['ldd', p]).stdout.splitlines() if 'not found' in l]
        return bad[:10], len(elf)

    def tests(self):
        mk = [d for d in glob.glob(self.src + '/*/Makefile') if re.search(r'^check:', open(d, errors='replace').read(), re.M)]
        if not mk:
            return 'none'
        env = dict(os.environ, **self.env, DISPLAY=':99', SUNPORT_ENV='')
        try:
            r = sh(['gmake', '-k', 'check'], cwd=os.path.dirname(mk[0]), env=env, timeout=self.args.test_limit)
            out, rc, late = r.stdout, r.returncode, ''
        except subprocess.TimeoutExpired as e:
            out, rc, late = (e.stdout or b'').decode(errors='replace') if isinstance(e.stdout, bytes) else e.stdout or '', 1, ', then hung'
        open(f'{self.args.out}/logs/{self.name}.check.log', 'w').write(out)
        p, f = len(re.findall(r'^PASS:?', out, re.M)), len(re.findall(r'^FAIL:?', out, re.M))
        return (f'{p} passed, {f} failed' if p + f else 'no test cases' if rc == 0 else 'hung' if late else 'error') + (late if p + f else '')


def order(names):
    """Our own packages first when others need them; adds missing ones."""
    out, seen = [], set()

    def visit(n):
        if n in seen:
            return
        seen.add(n)
        info = sh(['bash', HERE + '/run-recipe.sh', 'info', recipe(n), '/x', '/x']).stdout
        for d in re.search(r'^depends=(.*)', info, re.M).group(1).split():
            d = re.split('[<>=]', d)[0]
            if recipe(d):
                visit(d)
        out.append(n)
    for n in names:
        visit(n)
    return out


ap = argparse.ArgumentParser()
for s in (signal.SIGTERM, signal.SIGHUP):
    if signal.getsignal(s) != signal.SIG_IGN:   # nohup
        signal.signal(s, lambda n, _: sys.exit(128 + n))
ap.add_argument('--recipes', required=True); ap.add_argument('--out', required=True)
ap.add_argument('--ours', default='packages', help='NAME/patches/, and NAME/PKGBUILD to override a recipe')
ap.add_argument('--store', default=HERE + '/cache', help='finished packages, and index.json')
ap.add_argument('--tests', action='store_true')
ap.add_argument('--test-limit', type=int, default=150, metavar='SECONDS', help='stop a package\'s tests after this long')
ap.add_argument('--build-limit', type=int, default=3600, metavar='SECONDS', help='stop one step of a build after this long')
ap.add_argument('--cache', action='store_true', help='reuse earlier builds of unchanged packages'); ap.add_argument('packages', nargs='+')
args = ap.parse_args()
args.recipes, args.ours, args.out, args.store = (os.path.abspath(d) for d in (args.recipes, args.ours, args.out, args.store))
args.state, args.keys = {}, {}
for d in (args.store, args.out + '/logs', args.out + '/changes', WORK + '/bin', WORK + '/dist', PREFIX + '/include', PREFIX + '/lib'):
    os.makedirs(d, exist_ok=True)
# The list of packages to review may have grown since these were built.
for name, why in SENSITIVE.items():
    for f in glob.glob(f'{args.store}/{name}-' + '?' * 16 + '.json'):
        r = json.load(open(f))
        if r['name'] == name and r.get('review') != why:
            json.dump(dict(r, review=why), open(f, 'w'), indent=1)
unknown = [n for n in args.packages if not recipe(n)]
if unknown:
    sys.exit('no recipe for: ' + ' '.join(unknown))
args.repo = Repo()
todo = args.todo = order(args.packages)
print('order:', ' '.join(todo), flush=True)
results = []
for n in todo:
    port = Port(n, args, args.repo)
    try:
        r = port.run()
    except Exception as e:   # a bug here must not cost the other packages
        import traceback
        r = dict(name=n, version='?', status='failed', attempts=0, seconds=0, rules=port.applied, patches=[], tests=None,
                 review=None, deps_missing=[], error='sunport: ' + traceback.format_exc()[-1500:])
        args.state[n] = 'failed'
    results.append(r)
    print(f"{n:24} {r['status']:9} {'(cached) ' if r.get('cached') else ''}{r['attempts']} tries {r['seconds']:5}s  {' '.join(a['rule'] for a in r['rules'])}"
          f"  tests: {r['tests']}" + (f"  UNRESOLVED {r['unresolved']}" if r.get('unresolved') else ''), flush=True)
    if r['status'] in ('failed', 'blocked'):
        print('    missing:', r['deps_missing'], '\n    ' + r['error'][-1800:].replace('\n', '\n    '), flush=True)
    json.dump(results, open(args.out + '/results.json', 'w'), indent=1)
# What the build hands over: only this run's packages, in build order, and none
# whose own dependencies did not build.
built = []
for r in results:
    if args.state[r['name']] == 'ok' and all(d in built for d in r['runtime']['ours']) \
            and not r['stand_ins'] and not any('ours' in d for d in r['deps_missing']):
        built.append(r['name'])
json.dump([dict(name=n, key=args.keys[n], files=f'{n}-{args.keys[n]}.tgz', info=f'{n}-{args.keys[n]}.json') for n in built],
          open(args.store + '/index.json', 'w'), indent=1)
with open(args.out + '/report.md', 'w') as f:
    f.write('| Package | Version | Result | Tries | Seconds | Fixes | Tests | Review |\n|---|---|---|---|---|---|---|---|\n')
    for r in results:
        f.write(f"| {r['name']} | {r['version']} | {r['status']} | {r['attempts']} | {r['seconds']} | "
                f"{', '.join([a['rule'] for a in r['rules']] + r['patches'])} | {r['tests']} | {r['review'] or ''} |\n")
