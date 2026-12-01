# Third-party notices

SIRR itself is licensed under the GNU General Public License, version 3 or later
(see [LICENSE](LICENSE)).

The source repository contains only SIRR's own code. The installation
packages published as release files (the Windows package
`sirr-<version>-windows-x64.zip` and the offline bundle
`sirr-offline-<version>.zip`) also contain the third-party components below,
unchanged, as their publishers release them. Each keeps its own license.

## Kaitai Struct compiler 0.11

- Where: `app/tools/kaitai-struct-compiler/` (Windows package),
  `tools/kaitai-struct-compiler-0.11.zip` (offline bundle)
- Used by: `sirr protocol add`, which runs it as a separate program to turn a
  `.ksy` schema into a Python parser. SIRR does not link to it. The parsers it
  generates are not covered by its license.
- License: GNU General Public License, version 3 or later. The full text is in
  [packaging/licenses/kaitai-struct-compiler-GPL-3.0.txt](packaging/licenses/kaitai-struct-compiler-GPL-3.0.txt)
  and, in the packages, next to the compiler and in `licenses/`.
- Source code: <https://github.com/kaitai-io/kaitai_struct_compiler/tree/0.11>
- Libraries inside it (`lib/`): Scala standard library (Apache License 2.0),
  scopt (MIT), fastparse, geny and sourcecode (MIT), SnakeYAML (Apache
  License 2.0).
- The `formats/` folder is the Kaitai Struct format gallery as shipped with
  the compiler. Each `.ksy` file there states its own license in its
  `meta/license` field.

## Eclipse Temurin Java runtime 21

- Where: `app/tools/jre/` (Windows package), `tools/OpenJDK21U-jre_*`
  (offline bundle)
- Used by: the Kaitai Struct compiler, which is a Java program.
- License: GNU General Public License, version 2, with the Classpath
  Exception. The license texts and notices of every module are in the
  runtime's own `legal/` folder and `NOTICE` file.
- Source code: <https://github.com/adoptium/temurin21-binaries> and
  <https://github.com/openjdk/jdk21u>

## Python 3.14 (embeddable package)

- Where: `app/python/` (Windows package only)
- License: Python Software Foundation License Version 2. The full text is in
  `app/python/LICENSE.txt`.
- Source code: <https://www.python.org/downloads/source/>

## Python packages

Installed in `app/lib/` (Windows package) or as wheels in `wheels/` (offline
bundle). Each package's license text is in its `.dist-info` folder.

| Package | License | Needed for |
| --- | --- | --- |
| kaitaistruct | MIT | running the generated parsers |
| rich | MIT | the terminal monitor |
| PyYAML | MIT | reading `.ksy` schemas |
| Pygments, markdown-it-py, mdurl | BSD-2-Clause, MIT, MIT | used by rich |
| pip, colorama | MIT, BSD-3-Clause | installing on the target machine (offline bundle) |
| pytest and its dependencies | MIT and others, see each `.dist-info` | running the tests (offline bundle) |

## Windows launcher

- Where: `app/launcher/t64.exe` (Windows package), from which the installer
  makes `sirr.exe`.
- From: distlib, as vendored in pip. License: Python Software Foundation
  License.
