# SunPort

SunPort builds Linux packages on illumos. It takes an Arch Linux `PKGBUILD`,
builds it, reads the failure, applies a known fix and starts again from clean
sources, until the package builds or no fix matches. It was written to bring
the OpenSun OS desktop to illumos, and it is early work: read what it changed
before you trust a package.

## Use

You need an x86_64 illumos system (tested on OmniOS r151060) and root. Use a
machine you can throw away: builds run as root and install into `/opt/opensun`
on the running system.

    ./setup-vm.sh          # pkgsrc's illumos binaries, for tools and dependencies
    ./sunport.py --recipes DIR --out DIR [options] PACKAGE...

`run-ci.sh` shows a full setup, with the compiler and tools to install first.

| Option | Means |
| --- | --- |
| `--recipes DIR` | Where the recipes are, as `DIR/NAME/PKGBUILD` |
| `--out DIR` | Where the report, logs and changes go |
| `--ours DIR` | Your patches in `DIR/NAME/patches/`, and a `DIR/NAME/PKGBUILD` to use instead of the imported one (default `packages`) |
| `--store DIR` | Finished packages (default `cache/` next to the tool) |
| `--tests` | Also run each package's own tests |
| `--test-limit SECONDS` | Stop a package's tests after this long (default 150) |
| `--build-limit SECONDS` | Stop one step of a build after this long (default 3600) |
| `--cache` | Reuse earlier builds of unchanged packages |

SunPort moves `/usr` in a recipe, and in the scripts and settings that come with
it, to `/opt/opensun`, because `/usr` belongs to the
illumos base. Dependencies without a recipe come from
[pkgsrc's illumos binaries](https://pkgsrc.smartos.org/).

## Files

| File | Does |
| --- | --- |
| `sunport.py` | The loop, dependencies, reports |
| `run-recipe.sh` | Runs a `PKGBUILD` on illumos, in place of `makepkg` |
| `rules.py` | The known fixes, each with its reason. `test_rules.py` checks them |
| `test_build.sh` | Checks what a change rebuilds, with toy packages |
| `pkgmap.tsv` | Arch package names to pkgsrc names, or "part of illumos", "Linux only" |
| `coverage.py` | How many of the packages we use exist for illumos already |
| `xwd2png.py` | Turns the virtual screen's picture into a PNG |
| `run-ci.sh`, `setup-vm.sh`, `after.sh` | The CI run: set up the VM, build, start the desktop and photograph it |

## Results

- **untouched**: built as it was
- **auto**: built after rules from `rules.py`
- **patched**: needed a source patch from `NAME/patches/`
- **blocked**: waits for another of our packages
- **failed**: needs work by hand

`OUT/changes/NAME.diff` holds every change made to a package, with the
reason. A build that works is not proof that a fix is right, so read these.
Packages marked for review handle passwords, power, network or disks and need a
person's review whatever the result. The move from
`/usr` to `/opt/opensun` in the recipe and the files that come with it is the
same everywhere and is not listed.

## What gets rebuilt

With `--cache`, a package is taken from the store when nothing that went into it
changed: its recipe, our patches, the way we build, the rules it needed, and our
own packages it depends on. Changing one package rebuilds everything that needs
it. A stored package is also rebuilt when a library it uses has gone from pkgsrc.

## Finished packages

The store (`cache/`, or `--store`) holds:

| File | Holds |
| --- | --- |
| `index.json` | This run's packages in build order, without those whose own dependencies failed |
| `NAME-KEY.tgz` | The installed files, rooted at `/` |
| `NAME-KEY.json` | Version, licence and so on (`meta`), result (`status`), run-time dependencies (`runtime`), rules and patches used, tests, and `review` |
| `NAME-KEY.diff` | Every change made to the package, if any |

`runtime` splits dependencies into `ours`, `pkgsrc` (name and the version it was
built with), `base` (part of illumos) and `missing`. KEY changes when the package
has to be published again. When `review` is set, a person must read the changes
before it is published.

## License

Copyright 2026 Abdon Morales. SunPort is under the
[Common Development and Distribution License 1.0](LICENSE) (CDDL), the license
illumos uses. The packages it builds, and patches for them, are under their own
licenses.
