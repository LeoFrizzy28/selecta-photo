# Licence texts of the system libraries included in the executables

Downloaded on 28/11/2026 from the official sources listed below, unmodified (except `libuuid.txt`,
which joins libuuid's `COPYING` file and the BSD-3-Clause text it refers to).
`packaging/third_party_licenses.py` puts them into `THIRD_PARTY_LICENSES.txt` for the libraries
that PyInstaller copies from the system or from the Python installation (not from the wheels,
which carry their own licence files). To update them: download again from the same source and
update the SHA-256.

| File | Source | SHA-256 |
| --- | --- | --- |
| `openssl.txt` | <https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt> | `7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a` |
| `sqlite.txt` | <https://raw.githubusercontent.com/sqlite/sqlite/master/LICENSE.md> | `c9053892d578840a196d588ff68baa9bc0f5240eb215fb9cf91cd6b0b3209305` |
| `zlib.txt` | <https://raw.githubusercontent.com/madler/zlib/develop/LICENSE> | `e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2` |
| `bzip2.txt` | <https://gitlab.com/bzip2/bzip2/-/raw/master/COPYING> | `452871c08826ffb38b1a77960f23ef9c4b8b457887c3a6b691b7d42e882426e3` |
| `xz.txt` | <https://raw.githubusercontent.com/tukaani-project/xz/master/COPYING> | `616a3ad264ce29b8f1cb97e53037b139d406899ca8d1f799651e17bfa09830b8` |
| `xz-0bsd.txt` | <https://raw.githubusercontent.com/tukaani-project/xz/master/COPYING.0BSD> | `0b01625d853911cd0e2e088dcfb743261034a091bb379246cb25a14cc4c74bf1` |
| `libffi.txt` | <https://raw.githubusercontent.com/libffi/libffi/master/LICENSE> | `17b64dc60f3b6897a60f971e288b973f655c2edcdf08b25f3c3dd5549857881c` |
| `libuuid.txt` | <https://raw.githubusercontent.com/util-linux/util-linux/master/libuuid/COPYING + Documentation/licenses/COPYING.BSD-3-Clause> | `93724c3394bd50e2eb7fb5f5bdc590a5269f4b8a3828c8b02c608ac7d4090d4e` |
| `zstd.txt` | <https://raw.githubusercontent.com/facebook/zstd/dev/LICENSE> | `7055266497633c9025b777c78eb7235af13922117480ed5c674677adc381c9d8` |
| `gcc-exception.txt` | <https://www.gnu.org/licenses/gcc-exception-3.1.txt> | `9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74` |
| `gpl-3.0.txt` | <https://www.gnu.org/licenses/gpl-3.0.txt> | `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` |
| `expat.txt` | <https://raw.githubusercontent.com/libexpat/libexpat/master/expat/COPYING> | `31b15de82aa19a845156169a17a5488bf597e561b2c318d159ed583139b25e87` |
| `cpython-3.14.10-license.rst` | <https://raw.githubusercontent.com/python/cpython/v3.14.10/Doc/license.rst> | `8a7329b25131f64b2bea284155f0824876b1af9f4a2f970e6335751d97dfa6dd` |
| `cpython-3.13.17-license.rst` | <https://raw.githubusercontent.com/python/cpython/v3.13.17/Doc/license.rst> | `952ac05720d7f1dcb63589b35eb0931b1442eb250230a4ad31198eddf0ad6abc` |
