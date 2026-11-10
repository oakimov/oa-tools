# MacPorts: download endpoints for `port install`

Research notes on where build binaries / packages are downloaded from during
`port install`. Verified against MacPorts base 2.12.5 and the macports-ports
tree on 2026-08-16.

There are three distinct download layers. Only the first two are under
MacPorts' control; the third is fetched by the software being installed
itself.

---

## 1. Prebuilt binary archives (.tbz2) — the `archivefetch` target

When an archive exists for the port/os/arch and `buildfromsource` is
`ifneeded` (the default), `port install` first tries to fetch a ready-made
`.tbz2` package instead of building from source.

- Driver: `base/src/package1.0/portarchivefetch.tcl`
- Mirror list: `_resources/port1.0/fetch/archive_sites.tcl` in the
  macports-ports tree (this is what ships the default `macports_archives`
  site).

### Endpoints (`archive_sites.tcl:43-59`)

Primary server first (that ordering matters), then mirrors, all tagged
`nosubdir`:

| Host / path | protocol |
|---|---|
| `packages.macports.org` (Fastly) | https on Darwin 16 or > 18 & all non-Darwin; else http |
| `nue.de.packages.macports.org` | https |
| `mirror.fcix.net/macports/packages` | http |
| `aarnet.au.packages.macports.org/macports-archives` | http |
| `atl.us.packages.macports.org` | http |
| `bos.us.packages.macports.org` | https |
| `cph.dk.packages.macports.org` | https |
| `fco.it.packages.macports.org` | http |
| `fra.de.packages.macports.org` | https |
| `jog.id.packages.macports.org/macports/packages` | http |
| `kmq.jp.packages.macports.org` | https |
| `mse.uk.packages.macports.org` | https |
| `pek.cn.packages.macports.org/macports/packages` | https |
| `mirror.sjtu.edu.cn/macports/packages` | https-only |
| `vie.at.packages.macports.org` | https |

(Servers without a cert that covers the macports.org hostnames, or serving
users on old macOS, stay on plain http — see the protocol table below.)

### URL shape

```
<scheme>://<host>/<portname>/<portname>-<version>_<revision>.<platform>_<os.major>.<arch>.tbz2
```

Example from base tests:
`http://packages.macports.org/db_select/db_select-0.1_3.darwin_14.noarch.tbz2`

A sibling `.tbz2.rmd160` signature file is fetched alongside and verified
against the pubkeys in `/opt/local/share/macports/keys/archives/`.
Archive contents are not checksummed by port; trust comes from the signed
+ pubkey-verified archive (itself rsync-admin-controlled).

Ports-tree `macports_archives` overrides: drop a custom `name`/`urls`/
`type`/`prefix` entry into `/opt/local/etc/macports/archive_sites.conf`
(a `macports_archives` entry there shadows the default).

---

## 2. Source build distfiles — the `fetch` target

If MacPorts builds from source, the source tarball comes from that
Portfile's `master_sites` (e.g. GitHub releases, npm registry, project
`homepage`). `mirror://...` tags marshal a set of official distfile mirrors
(`distfiles.macports.org` and friends).

### `devel/bun` distfile (current npm-PortGroup Portfile)

- `https://registry.npmjs.org/bun/-/bun-1.3.14.tgz` — a **6,068-byte
  wrapper** package, not the runtime. This is the only file the port
  checksums.

### `devel/bun` build binaries (previous from-source revision, `76e2a6fc064`)

Before moving to the npm PortGroup, `devel/bun` compiled from source and
fetched prebuilt *build tools* (not the shipped binary) from GitHub
releases:

| artifact | endpoint |
|---|---|
| bootstrap bun (prior release, used as build tool) | `https://github.com/oven-sh/bun/releases/download/bun-v<VER>/bun-darwin-<arch>.zip` |
| prebuilt Zig compiler | `https://github.com/oven-sh/zig/releases/download/autobuild-<commit>/bootstrap-<arch>-macos-none.zip` |
| prebuilt WebKit | `https://github.com/oven-sh/WebKit/releases/download/autobuild-<sha>/bun-webkit-macos-<arch>.tar.gz` |
| source tarball | `https://github.com/oven-sh/bun/archive/refs/tags/bun-v1.3.14.tar.gz` |

These match the distfiles still sitting in
`/opt/local/var/macports/distfiles/bun/` from the machine's install of
`bun @1.3.14_1`.

---

## 3. The runtime binary — fetched by npm's postinstall, not by port fetch

The npm `bun` package is a shim: `"postinstall": "node install.js"`.
During `npm install -g` (which the npm PortGroup's `destroot` runs), that
script resolves `@oven/${platform.bin}` and downloads the actual runtime
from the npm registry:

- `https://registry.npmjs.org/@oven/bun-darwin-aarch64/-/bun-darwin-aarch64-1.3.14.tgz`
  (also `bun-darwin-x64` / `bun-darwin-x64-baseline` per platform;
  ~63 MB unpacked, verified via `npm view @oven/bun-darwin-aarch64`.)

`install.js` has a direct `downloadBun()` fallback fetching the same URL,
and for win32 (and other non-registry paths) a
`curl -fsSL https://bun.com/install | bash` fallback.

Supply-chain consequence for the port: only the 6 KB shim is checksummed;
the ~63 MB runtime tarball is fetched un-checksummed by the package's own
postinstall during `destroot`. Identical exposure to `npm-1.0`.

---

## Protocols for `packages.macports.org`

Decided per-client at runtime in `archive_sites.tcl:16-18`:

```tcl
variable letsencrypt_https_or_http [expr {${os.platform} ne "darwin" ||
    ${os.major} == 16 || ${os.major} > 18 ? "https" : "http"}]
variable fastly ${letsencrypt_https_or_http}
```

| Darwin `os.major` | macOS | protocol used |
|---|---|---|
| ≤ 15 | ≤ 10.11 El Capitan | http |
| 16 | 10.12 Sierra | https |
| 17–18 | 10.13–10.14 Mojave | http |
| > 18 (21, 22, 24, …) | 10.15 Catalina and newer | https |

Root cause (explained in the file comment): after the DST Root CA X3 expiry
(2021-09), the bundled libcurl on macOS 10.13–10.14 and older can no longer
verify the servers' Let's Encrypt certificates, so those platforms are
pinned to http. Newer macOS and all non-Darwin platforms use https.

Live probe (Darwin 24): `https://packages.macports.org/` → HTTP 200, TLS
verify 0. `http://packages.macports.org/` also answers 200 directly
(no redirect).

---