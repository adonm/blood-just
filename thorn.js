// Build blood-just in Thorn's sandbox with a pinned Blood 0.0.22 toolchain.
// The custom blood recipe intentionally omits cxxruntime: Thorn's RPATH
// rewriting would otherwise mutate the compiler binary, which verifies its
// own std-store hash. The clang seed mirrors clang-bootstrap but takes the
// two small runtime libraries it needs directly from Debian packages instead
// of building xz/ncurses from source.
const linux = thorn.platform === "linux-amd64"
const libc = linux ? thorn.import("libc") : null
const gcc = linux ? thorn.import("gcc") : null
const coreutils = linux ? thorn.import("coreutils") : null
const ffi = linux ? thorn.import("ffi") : null
const zlib = linux ? thorn.import("zlib") : null
const zstd = linux ? thorn.import("zstd") : null

const clang = linux ? thorn.unpack({
  name: "clang-just",
  version: "19.1.7",
  sysroot: true,
  requires: [libc, gcc, coreutils, ffi, zlib, zstd],
  links: { "bin/clang": "clang-19", "bin/ld.lld": "ld.lld-19", "bin/llvm-profdata": "llvm-profdata-19" },
  archives: [
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/clang-19_19.1.7-3~deb12u1_amd64.deb", sha256: "89ab931a9bbfd567a76df3141af5d5ec67b01d800150e614f2c9bf4671da9b08", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/libclang-common-19-dev_19.1.7-3~deb12u1_amd64.deb", sha256: "811c2d398ad772204ec05ffde485cbbc4c210abc5dcf0068ff9ca3e647591ce7", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/libclang-cpp19_19.1.7-3~deb12u1_amd64.deb", sha256: "5daa784e1d747db320c16604729ffa805e6bfd72d3ac0b7cb0ee5f1a7ebc8aae", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/libllvm19_19.1.7-3~deb12u1_amd64.deb", sha256: "6edf3a8b28495cdba883d9760e0dca1a81983fc497a5f989dc64d0d96d23b4aa", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/lld-19_19.1.7-3~deb12u1_amd64.deb", sha256: "416e084363a16a7060eaa6343ed641dfe864b8208c39170ee00a5679e4b486a2", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/z/z3/libz3-4_4.8.12-3.1_amd64.deb", sha256: "6221ca25ad5abcfbe1965801029d85a88b4775320384b4b716de8fab7a4d2f7a", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/libx/libxml2/libxml2_2.9.14+dfsg-1.3~deb12u6_amd64.deb", sha256: "4460e39dda10a815881374217cde08474747cfa018358cd8612c14b390eff53b", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/i/icu/libicu72_72.1-3+deb12u1_amd64.deb", sha256: "f7f6f99c6d7b025914df2447fc93e11d22c44c0c8bdd8b6f36691c9e7ddcef88", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/libe/libedit/libedit2_3.1-20221030-2_amd64.deb", sha256: "1cf14abf2716d3279db12d0657a5737cf70074a1e71d3bdf73206625e3c89ce6", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/libb/libbsd/libbsd0_0.11.7-2_amd64.deb", sha256: "bb31cc8b40f962a85b2cec970f7f79cc704a1ae4bad24257a822055404b2c60b", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/libm/libmd/libmd0_1.0.4-2_amd64.deb", sha256: "03539fd30c509e27101d13a56e52eda9062bdf1aefe337c07ab56def25a13eab", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/libclang1-19_19.1.7-3~deb12u1_amd64.deb", sha256: "0e5cf7d98563ef2c74339d608b219a2b113e7c91c2834dabaeee423ce3bf2f96", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/x/xz-utils/liblzma5_5.4.1-1+deb12u1_amd64.deb", sha256: "f96d8876b53ec89d76a992bc199679b818cf518225a768954d9451fb556a4eb7", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/n/ncurses/libtinfo6_6.4-4_amd64.deb", sha256: "072d908f38f51090ca28ca5afa3b46b2957dc61fe35094c0b851426859a49a51", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/llvm-19_19.1.7-3~deb12u1_amd64.deb", sha256: "f91492c5b361ff12f540b9f6145cf638b5e0fb3f145fceabd6c4b9540eab4bf9", prefix: "deb" },
    { url: "https://snapshot.debian.org/archive/debian/20261218T024810Z/pool/main/l/llvm-toolchain-19/libclang-rt-19-dev_19.1.7-3~deb12u1_amd64.deb", sha256: "872464dcd1aa3538e417e177f74a4c549b19313acaa1fe9465d32b936e9ef8eb", prefix: "deb" },
  ],
}) : null

const blood = linux ? thorn.build({
  name: "blood-bin",
  version: "0.0.22",
  source: {
    url: "https://github.com/anomalyco/blood/releases/download/v0.0.22/blood-0.0.22-linux-x86_64.tar.gz",
    sha256: "f2189452575967f00d754e8a9c67dc6a915f9d8e8110b65514dcf52547e20b7b",
    strip: 0,
  },
  requires: [libc],
  script: `
    mkdir -p "$out/bin" "$out/lib/blood"
    for f in blood blood-dev std-store share README.md THIRD-PARTY-NOTICES.md UNICODE-LICENSE.txt LICENSE; do
      if [ -e "$f" ]; then cp -R "$f" "$out/lib/blood/"; fi
    done
    ln -s ../lib/blood/blood "$out/bin/blood"
  `,
}) : null

export default linux ? thorn.build({
  name: "blood-just",
  version: "1.60.0",
  source: ".",
  tools: [blood, clang],
  script: `
    mkdir -p "$TMPDIR/db" \
      "$out/bin" \
      "$out/share/man/man1" \
      "$out/share/bash-completion/completions" \
      "$out/share/zsh/site-functions" \
      "$out/share/fish/vendor_completions.d" \
      "$out/share/elvish/lib"
    BLOOD=blood BLOOD_JUST_DB="$TMPDIR/db" BLOOD_RELEASE_SYSROOT=/ \
      "$PWD/scripts/build-release.sh" "$out/bin/just"
    ln -s just "$out/bin/blood-just"
    "$out/bin/just" --man > "$out/share/man/man1/just.1"
    "$out/bin/just" --completions bash > "$out/share/bash-completion/completions/just"
    "$out/bin/just" --completions zsh > "$out/share/zsh/site-functions/_just"
    "$out/bin/just" --completions fish > "$out/share/fish/vendor_completions.d/just.fish"
    "$out/bin/just" --completions elvish > "$out/share/elvish/lib/just.elv"
  `,
}) : thorn.build({
  name: "blood-just",
  version: "1.60.0",
  source: ".",
  script: `echo "blood-just builds only on Linux x86-64" >&2; exit 1`,
})
