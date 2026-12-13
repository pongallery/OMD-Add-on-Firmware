# Development and testing method

How the firmware features in this repository are developed and proven, for contributors. This document contains
no OM firmware, no decodes and no byte dumps, on purpose (see 1.3).

## 1. Ground rules

1. **Never flash another model's image.** The model ID is checked by the camera's updater, but do not rely on
   that. This project targets the E-M10 Mark I only (model ID `0x1130`, server code `E113`, firmware v1.4). Other
   bodies (including the E-M10 Mark II) are used at most as read-only references.
2. **Keep recovery ready before any test.** Official firmware for going back, a full battery, and a known-good
   update route (the update mode does not run any of our code). Do not test on a camera you cannot afford to
   lose. Everything here was tested on one body; there is no warranty.
3. **Licence boundaries.**
   - Do not commit or share OM Digital Solutions firmware, decoded partitions, built firmware files, large byte
     excerpts, disassembly dumps, or logs that contain them. The OM licence forbids redistribution of the
     images and of blobs derived from them.
   - The repository carries tools, recipes (addresses, our own new bytes, hashes) and reference SHA-1s only.
     The *old* bytes are always read from the contributor's own official download.
   - `mndis` (MN10300 disassembler, derived from GNU binutils) is GPL and is kept separate from the Apache-2.0
     tools. `cmdada` (GPL-3.0) is cited only; none of its code is copied. Caduceus and fishcu (Apache-2.0) are
     references, credited in NOTICE.
4. **Nothing is written to the camera by the tooling.** Analysis and emulation run on the PC. Only the owner
   flashes, by hand, from a card.
5. If a step could stop the camera working and you are not sure, stop and ask the owner.

## 2. Developer workflow

```
official download  ->  decode LOCALLY  ->  build  ->  test  ->  (audit)  ->  field test
```

1. **Download.** The tool fetches the official E-M10 Mark I v1.4 firmware from the OM server; the user accepts
   the OM licence first (same as the end-user builder).
2. **Decode locally.** `oly_fw.py` splits the image into partitions and decodes them into local `.dec` files.
   These never leave the machine.
3. **Build.** The builder applies the recipes (address, expected old bytes by hash, our new bytes) to the local
   decodes and re-packs the image with a valid header, footer and checksum.
4. **Test.** The harness (section 3) runs on the local `.dec` files and the built image.
5. **Publish only recipes.** A change is shared as rows: address, length, SHA-1 of the old bytes, our new bytes.
   Large tables are kept as generator scripts plus hashes where possible; a row never contains OM bytes.

**Keeping the boundary.** A strict `.gitignore` excludes `*.BIN`, `*.bin`, `*.dec`, `*.part`, dumps, `out/`, run
directories and logs. The **pre-push check** (`tools/prepush_check.py`) refuses a push that contains any of
those, any file with a firmware signature, an oversized file, or a long hex string; given your own copy of the
official firmware (`--stock`) it also checks that no run of 16 or more literal bytes in a patch file occurs in it.

## 3. Verification ladder

Each rung catches things the one below cannot. A build is staged for a camera only after the ladder passes.

### 3.1 Feature manifest and byte oracle
- The **feature manifest** maps every patch row to the feature that owns it (looks, colour editor, wheel core,
  wheel UI, live-view bit, dial hooks, tables, HUD, guide text). A row the manifest does not know is
  "unmapped" and forces the full lane. A row with two owners changes both features.
- The **byte oracle** compares the new image with the last fully passing image ("the pin"): every byte outside
  the declared rows must be identical (decoded partitions, raw partition, headers, footers). A failure names
  the address and, if known, the row and owner. It catches stray edits, not defects inside declared rows.

### 3.2 Reference census
A static pass over the whole image for every address we use:
- **dangling references**: a pointer, jump or table entry that names bytes we removed or moved;
- **cave zones**: code or data placed in free space must sit in a verified-empty run with guard bytes on both
  sides, and nothing else may name that run by accident (LE32 coincidences are listed and declared);
- **runtime-written zones**: ranges the firmware itself writes at run time (buffers, cells) must contain no
  cave of ours; a watch with a positive control proves the walk really writes them.

### 3.3 Real-route emulation, with negative controls
- Each feature is exercised in an MN10300 emulator on its **real route** (the key path, the paint path, the
  dial reader), not on a hand-picked function: the same entry points the camera uses.
- Every check has a **negative control**: the same check run on the previous build must FAIL where the new
  feature is expected to change behaviour. A check that cannot fail proves nothing.

### 3.4 Mutant proofs
Defective images are built on purpose and the harness must reject each. Defect classes this caught or proved
catchable:

| defect | how it is caught |
|---|---|
| a cave inside a runtime-written buffer | census: runtime window must be untouched; key-route emulation |
| a clobbered register in a cave | route emulation shows the wrong effect on real clicks (not just the table) |
| value accumulation (a missing reset, value drifts each pass) | repeated-pass sequences give distinct values |
| a mirrored ring / table (bytes reversed) | data-image and real key-route checks, painted marks vs the model |
| a dangling reference (target erased, pointer kept) | census; emulation crash at the erased target |
| text in unloaded memory (a pointer to a region the firmware does not load or reads before our write) | found while testing the guide text, then added to the checks |
| re-entrancy (a cave with static save area used from more than one core) | design review + stress emulation; **not** proven by the harness |

Defects outside the declared rows (a stray byte in any partition) are the byte oracle's job and were each
proven to fail.

### 3.5 Fast lane vs full lane
- **Full lane**: every stage (about 43), hours of wall time and several GB per heavy stage. Required for release
  builds, for any unmapped row, and when two or more non-leaf features change.
- **Fast lane**: always runs the build, the byte oracle, the censuses and the lookup-table checks, then only the
  stages mapped to the features whose rows changed. A clean no-change run is about 17 minutes at pool 1; a
  one-feature change is tens of minutes (roughly 50 minutes for a HUD-only change at pool 1, estimate).
- Heavy stages are split in parts (each under about 3 GB except one), with verdicts proven identical to the
  unsplit run.
- After every full-lane pass, the passing image becomes the new pin.

### 3.6 Independent dual audits
Before a build is staged, two independent reviewers (different models) re-derive the claims from the rows and
the code, without the author's scripts, and each must return GO. Findings are folded in and the build is
re-checked.

## 4. Worked example: the HUD hint

**Problem.** In the colour wheel screen the owner could not tell which keys do what. The stock screen has no
room for a hint, and the stock hint is not text: it is three bitmap children of the panel.

**Design.** Cloning the stock hint would mean reshaping a 10-child panel object (about six coordinated stock
structures, none proven). Instead: draw our own small 4-bit bitmaps (a dark box with white glyphs, readable on a
white scene) after the wheel's paint routine, through the same draw call it already uses. A seven-byte hook at
the paint routine's exit jumps to a small cave that replays the draw call per hint piece from a table. Pieces
sit in verified-empty runs with guards; the "built once" flag lives in a spare line of the runtime buffer.

**Proofs.**
- Manifest: five rows, a leaf feature (HUD), so the fast lane applies.
- Census: the hook site is named only by the cave; no stray reference to the cave or the data; the runtime
  window stays clean.
- Emulation on the real paint route over the whole key walk: per pass exactly the expected number of extra draw
  calls, at the expected positions, with every other call unchanged and registers restored.
- Negative control on the previous build: the extra calls must be absent there.
- Mutants of the classes in 3.4 (cave in the buffer, dangling reference) fail as required.

**Field result.** The first version drew the hint on **layer 0** and looked grey and "transparent" on the
camera. A 16-swatch palette probe showed that layer 0 only has an alpha / grey ramp and no true white; the
stock bright labels (for example "HUE") are drawn on **layer 1**, whose palette has an opaque near-white
(index 4) and a dark colour (index 12). The next build drew the same art on layer 1 and the owner confirmed the
hint is bright white like the stock label, with no leftover after leaving the screen.

**Lesson.** A palette index is not a colour until you know *which layer's palette* it indexes. The emulator
shows which calls are made, not what they look like; appearance needs a camera probe.

## 5. Lessons learned

- Prove the check can fail (negative control) before trusting that it passes.
- "The table is right" is not "the route is right": test through the real key and paint paths.
- Free space is not free if the firmware writes it at run time; census the runtime zones.
- Guard bytes and an exact-reference census catch most dangling and overlapping caves.
- Reuse a mechanism the camera already proved (same call, same hook) before inventing a new one.
- Appearance (colour, transparency, glyphs) needs a field probe; emulation cannot see it.
- Keep one change class per build so a field result points at one cause.
- Do not rerun heavy stages for features that did not change, but let a release always run the full lane.
- Write results down as dated entries; do not rewrite history.

## 6. Tools status

The generic tools (firmware splitter / decoder, the MN10300 emulator, the census, the byte oracle, the fast
lane) are **to be published later**, cleaned of project-specific folder chains and of any firmware-derived data.
The GPL parts (`mndis`, from binutils) will be published **separately** under their own licence, not mixed into
the Apache-2.0 repository. Until then this document describes the method only.

## E-M10 Mark III v1.2 stock inspection

`python om10mi.py inspect-mk3 /path/to/OLY_E_130_1200_0000_0000.BIN`

The inspector uses a local copy of the E130 stock file. It checks the whole-file
SHA-256, model ID, partition checksums and decoded hashes against
[the firmware research inventory](https://github.com/fishcu/oly_fw_analysis/blob/main/provenance/firmware-inventory.json).
It also checks that re-encoding each decoded payload exactly restores its input.
The command prints metadata and exits without writing files. Container addresses
in the report do not establish runtime addresses.

## E-M10 Mark III Soft Tone experiment

The stock update used for offline verification was the 91,445,280-byte
`OLY_E_130_1200_0000_0000.BIN` from the public archive listed in the
[firmware research inventory](https://github.com/fishcu/oly_fw_analysis/blob/main/provenance/firmware-inventory.json).
The whole-file hash and all four decoded partition hashes matched the inventory.

The stock Mark I Muted luma table has one exact match across the four Mark III
partitions. It starts at decoded partition 0 offset `0x4d748e`. Adjacent tone
tables retain their order, and MN10300 disassembly confirms the corresponding
selector references the table at `0x608d74ae`. The first-stage Mark I tone table
does not have an exact match, so this experiment changes only the matched
luma table and remains separate from the Mark I look pack.

Run `python om10mi.py build-mk3 /path/to/OLY_E_130_1200_0000_0000.BIN` to generate
the experimental image locally. The stock file is identified by SHA-256 before
patching. The output curve has 256 monotone 10-bit entries, preserves both
endpoints, and changes each value by at most 20 levels. A second container
decoder verified the generated image. Only the target table and the affected
partition checksum differ from stock. The expected output SHA-256 is
`fa29a5275db469402cc10d64ef6d037dee9a568d8ea024948431a0b4a0a55633`.

Offline checks establish container integrity and patch scope. The exact effect
on camera, acceptance of a modified update, and recovery are still unverified.

A field tester reported rapid blinking at the end of the Soft Tone SD update
and provided a subsequent JPEG. The before-and-after framing differs, so this
does not establish the tone change. The same tester reported a successful
stock v1.2 reinstall from SD before the Soft Tone update. Recovery from a
failed boot and restoring stock after Soft Tone have not been tested.

## E-M10 Mark III Eterna Tone experiment

This experiment reconstructs the original Mark I v94 look pack from a local
E113 v1.4 update and validates the result against its published hash. It uses
the 256-entry slot 1 Eterna T2 luma table to replace the stock E130 Muted luma
table. The upstream matrix and per-channel curves need separate Mark III
mapping. Select Muted when comparing JPEGs. The experiment adds no menu entry.

Run this from the repository root with both original update files:

```sh
python om10mi.py build-mk3 OLY_E_130_1200_0000_0000.BIN --eterna-from OLY_E_113_1400_0000_0000.BIN
```

The output is `out/E130-v1.2-eterna-tone-test.BIN`. Omitting `--eterna-from`
keeps the existing Soft Tone output and output name. Both stock inputs are listed
in the [firmware research inventory](https://github.com/fishcu/oly_fw_analysis/blob/main/provenance/firmware-inventory.json).

An independent decoder confirmed that the Eterna result preserves all headers
and the other three partitions byte for byte, and changes only the 512-byte
Muted table in the decoded main partition and its footer checksum. The expected
output SHA-256 is
`a7bdee1ee67da5c3961cf11c7e0c40941b59973fc0164a163876c3bec9378b9c`.
The first camera capture is recorded below. Controlled tone comparison is pending.

Run `python om10mi.py verify-mk3 /path/to/image.BIN` to identify a saved
stock v1.2, Soft Tone, or Eterna Tone image before recording a test. The
command checks the full file against the published SHA-256 values and exits
with status 2 for an unknown image or unreadable file.

### Mark III tone selector and colour mapping

Static analysis of the E130 v1.2 decoded main partition shows that the
table at `0x608d74ae` is selected by the signed tone adjustment `-1` on
the common selector path. The selector applies a built-in `-1` bias
for Picture Mode value 3 (Muted). A zero user adjustment therefore
selects the patched table on that path. That table can also be selected
by other Picture Modes at some adjustment values. For comparisons, use
Muted with its contrast setting at 0 and keep the other picture settings
fixed. This is a static finding, with other mode and adjustment
combinations still to be checked on camera.

The Mark I v94 RGB tone tables use three adjacent channels of eight
segments. A scan of the stock main partitions for that record layout,
with 128-step inputs, continuous slopes and 10-bit outputs, found no
matching channels in E113 or E130 stock. The same scan found 51 in the
verified E113 v94 build (17 colour slots). The v94 table is installed
by its added code, so locating the equivalent E130 parameter writer
is a prerequisite for a channel-tone port. The measured Mark I colour
matrix did not match a contiguous nine-value matrix in either stock
main partition using the signed 16-bit and 32-bit encodings tested.
That search does not establish the storage or runtime layout of the
E130 matrix.

On one E130 body, the tester supplied JPEGs taken after the Eterna Tone
and Soft Tone installations at matching manual ISO, aperture and
shutter speed. The setup used Auto WB, and the framing changed between
samples, so the evidence confirms capture after installation and leaves
the relative tone response open. A fixed-WB RAW+JPEG reference set was
subsequently captured for the next comparison.

#### Matrix normalization and RGB output

The original Mark I matrix normalizer at `0x7de12916` matches all 115 bytes
of the E130 matrix normalizer at `0x607a7def`. Each normalizes nine signed
16-bit coefficients with row totals of 128. In the v94 Mark I image the
call at `0x7de12a4e` is redirected to the slot-matrix code. In stock E130
the corresponding call is at `0x607a7f2b`. E130 also has a second native
call at `0x607a8030`, where the caller packs normalized coefficients
for the image request. The shared normalizer establishes the arithmetic.
The callers still need to be traced through JPEG capture and RAW Data Edit
to identify a matrix insertion point and verify Muted-only selection.

Mark I v94 copies 48 words to the image request at offset 136 and sets
bit `0x10000` in the control word at offset 4. The stock Mark I writer
at `0x7dde561b` consumes that block with the same condition. E130 has a
corresponding writer at `0x6074ebe6`, confirmed by its surrounding copy
loops and both callers at `0x6074e4f7` and `0x6074e519`.
The E130 loop at `0x6074ec16` copies 48 words from request offset 128 to
hardware offsets 192 through 380 inclusive. This loop runs when bit
`0x1000` in the request word at offset 4 is clear. The hardware bases
supplied by the two E130 call sites are `0x9f001000` and `0x9f805000`.
The nearby luma-stage dispatcher call at `0x607aba9f` is a separate
anchor. It invokes `0x607ab17a`, which uses the request luma pointer
at offset 2608.

These are offline disassembly findings for the pinned stock images and
the verified Mark I v94 build. The RGB input record packing and its
initialization in each capture route still need verification before
using the Eterna channel curves on E130.

#### Native colour probes

`tools/probe_mk3_color.py` calls three stock E130 routines using bounded
synthetic requests in the
[external GNU MN10300 harness](https://github.com/fishcu/oly_fw_analysis/blob/main/docs/tooling/EMULATOR.md).
After building that harness separately, run:

```sh
python tools/probe_mk3_color.py OLY_E_130_1200_0000_0000.BIN OLY_E_113_1400_0000_0000.BIN --sim-tools /path/to/oly_fw_analysis/tools
```

The probe verifies E130 stock, reconstructs and verifies the E113 v94 donor,
and uses the donor's Eterna matrix and channel curves locally.

- The native tone selector reads the packed mode from request bytes 8–11
  and the signed adjustment from byte 1795. With otherwise zeroed synthetic
  requests, Muted/0 and Natural/−1 select the same table, while Muted/−1
  and Portrait/0 select different tables.
- The native matrix normalizer preserves the three row totals of 128 after
  applying the donor matrix to three test inputs. The odd/even fixtures check
  the native second-row condition directly. Inputs are synthetic calibration
  examples.
- With the Eterna channel records already in the synthetic request, the
  native RGB writer copies all 192 bytes into mock hardware registers at both
  mapped bases. With request bit `0x1000` set, the same output stays untouched.

The probe exercises the individual routines. It leaves the live request
producer, the capture and RAW Data Edit routing, and the ISP's interpretation
of the channel records unresolved. It writes no firmware or camera data.

#### RGB insertion prototype

With GNU cross-binutils installed, add
`--prototype-tool-prefix mn10300-elf-` to the native probe command. This
assembles the Eterna RGB prototype into simulator memory, replaces the
dispatcher tail at `0x607abab4` in that memory, and runs both the original and
prototype tails against the same synthetic context. The prototype calls the
original final stage before checking the packed Picture Mode, the signed
contrast adjustment, and the result of the stock tone selector.

The Muted/0 case fills 192 bytes at request offset 128 and clears the
RGB disable bit. The native writer then transfers those bytes to both
mock hardware banks. Natural/−1, Muted/−1, Muted/0 with an alternate
tone override, and Portrait/0 passed with byte-identical requests
against stock. The register checks include the stack pointer, status
word, return state and loop registers.

The test starts at the dispatcher tail with settings produced by the
stock primary settings builder from a synthetic image job.
The prototype addresses are used only in the simulator. The tentative
placement is padded in the downloaded image. Its runtime mapping,
ownership, and reachability from actual capture and RAW Data Edit
still need verification. The firmware builder emits the same
Soft Tone and Eterna Tone images as before.

#### Request routing and lab image

The native probe also runs the outer request dispatcher at `0x607a5dca`
and stops at the selected child routine. Inputs are the request type byte
at offset 16 and the operation word at offset 28. The observed routing is:

| Request type | Operation | Child routine | RGB prototype tail on that route |
| --- | --- | --- | --- |
| 0 or 16 | `0x01xx` | `0x607abd73` | Primary dispatcher, conditional |
| 0 or 16 | `0x02xx` | `0x607abda6` | Primary dispatcher, conditional |
| 3 | `0x0304` | `0x607abdee` | Bypassed |
| 3 | Other `0x03xx` | `0x607abdd0` | Secondary dispatcher, bypassed |
| 3 | `0x04xx` | `0x607abe42` | Secondary dispatcher, bypassed |
| 4 | Any | `0x607abe5a` | Bypassed |

The primary dispatcher at `0x607aba0b` can also skip its patched tail
through the predicate at `0x607a5ec0`. The test covers these low-level
route choices separately from the prototype tail. Mapping the capture
and RAW Data Edit user actions to these request values still requires
tracing their producers.

The tentative code and data region at `0x60932c00` falls inside a
linked-image range `0x60681800..0x6094a200`. Its endpoint alias uses the
same `0x1fd20000` virtual-to-container delta as the main payload. The
region and its guard bytes are padded in the stock update. A scan of all
four decoded partitions found one apparent literal address in the window.
It spans adjacent instructions at `0x61084798` and `0x6108479a` and is
not an address operand. Native code separately returns the nearby
address `0x60933000`; the linked range and padding alone cannot establish
which part of the gap is available at runtime.

A local lab image based on Eterna Tone was assembled and passed a second
container decoder, checksum validation, and a decoded byte comparison.
The only additions to the luma-only image are the dispatcher branch,
the prototype instructions and RGB table, plus the updated checksum.
The lab image is an offline test fixture and remains outside the repository
while live routing and runtime ownership are unresolved.

#### Boot load and playback request boundaries

The native probe executes the boot load selector for load number 2 up to
the flash-read call. Its two address arguments are `0xa0681800` and
`0x80961800`, the length is `0x2b1800`, and the mode is 257.
These aliases and the length place the prototype in the selected load
window `0x60681800..0x60933000`. This verifies the request to load the
range. Later writes, memory protection and execution on the physical
camera remain open.

The probe also runs the earlier task dispatcher at `0x607421d9`. It
checks six request types against the native function table and compares
all initialization writes against a sentinel-filled scratch buffer.
With modeled setup services, the type-4 handler reaches its alternate
image route when no prior parameter object is supplied. With an
existing object it skips that dispatch. This branch does not use the
prototype's primary tail.

In playback, the RAW-to-YCbCr worker at `0x60fbfb71` prepares a
124-byte request with operation `0x1006` for image service `0x4b`.
The source-side probe supplies synthetic input and modeled setup
services and stops before the native message-send call. It compares
the entire request for both the 640×480 and 1920×1440 forms, including
both dimension pairs and the conversion flag. The caller at
`0x60fbf3c9` supplies these dimensions with conversion kinds 2 and 1,
respectively. This worker is identified by its `play_rec_raw_to_yc`
diagnostic. Its use alone does not identify the RAW Data Edit save path.

#### Primary image dispatcher and Eterna RGB

The native request dispatcher accepts request types 0 and 16 with
operation words `0x0100` and `0x0200`. Both routes call the primary
dispatcher at `0x607aba0b`. With synthetic settings and modeled
parameter preparation, the probe follows both routes through the
original predicate at `0x607a5ec0`. A settings byte at offset 1807 of
1, 2 or 3, combined with a word at offset 12 of `0xa200` or
`0xa600`, selects the branch at `0x607aba65` ahead of the
RGB insertion point. The other tested combinations reach the
insertion point at `0x607abab4`.

The offline probe also follows the common task handler at
`0x607422dc` with settings from the stock packing routine and modeled
descriptor fields. The stock setup routine at `0x6074cefa` builds the
task context from a modeled allocator result. The probe verifies
the buffer pointers and the descriptor selected by `0x6074d502`.
For the tested type-0 and type-16 requests, the
input descriptor pointer in the job context addresses request offset 20.
The operation read by the task-level check at `0x60742719` from
descriptor offset 8 is therefore the same word the image dispatcher
reads at request offset 28. The pre-dispatch routine at `0x60796ed4`
also runs for these fixtures with optional preparation buffers absent.

The regular fixture selects an output descriptor at request offset
916. Preparation word `0x01010101`, which the stock writer at
`0x6076f799` emits for one of its branches, selects the output
descriptor at offset 1252. With the modeled output flag set,
both choices reach the Eterna tail for the tested `0x0100` request.

A combined prototype check follows that operation from image job
preparation through the return from the image dispatcher at `0x60742373`.
The stock selector at `0x60771076` chooses the single callback at
`0x6077114e` for the synthetic job. Its worker calls the preparation
routine at `0x607713d2`. The firmware copies 64 bytes from job offset 36
to request offset 20, including the operation at job offset 44. The
probe verifies every copied byte and routes the request with that word
in place.

It compares the entire output request with and without the RGB
prototype, then passes that request to the native RGB writer for both
mock hardware banks. The Muted/0 fixture clears the disable bit and
writes the 192-byte Eterna table. Muted/−1 and Natural/0 produce
byte-identical requests and bank contents against stock. The simulator
models job allocation, unrelated image stages, and the output status.
The fixture supplies operation `0x0100` in the input job. The copy
does not identify the upstream operation selected by the shutter path.

A descriptor with operation zero skips the dispatch call. The native
preparation predicate can also select the branch at `0x60742347`:
the fixture with preparation word 1 and no matching output flag bits
reaches that branch despite an operation of `0x0100`. Adding the
tested output flag allows dispatch. Once dispatched, the fixtures
reach either the Eterna RGB tail or the alternate path described above.
This establishes the conditions for the tested task layouts. The
descriptor and output flags used by a normal shutter event still
require evidence from the capture-side producer.

#### Primary settings producer

The stock wrapper at `0x6075d421` builds the primary request at
offset 10436 within the image job object. Its builder copies the
Picture Mode word from job offset 14 to request offset 10 and
initializes the selector word and request type to zero. It copies the
signed contrast byte, the neighboring tone override, and the image
kind from offsets 4751, 4752, and 4759 of the settings block at job
offset 36 into request offsets 1795, 1796, and 1807. An upstream
parameter-copy block at `0x607d90e9` copies the low byte of a
word at offset 22892 into that contrast field.

The offline probe supplies synthetic job settings and a zeroed request
buffer, then runs the wrapper, builder, and stock tone selector against
the resulting bytes. All five RGB prototype test cases use requests
from this builder.
This verifies the settings packing and Eterna RGB eligibility after
entry at the primary dispatcher tail. The operation word and earlier
dispatch decisions for a real shutter event still need tracing.

#### Type-3 conversion request producer

The stock producer at `0x60741197` packs a conversion input and passes
it to the task entry at `0x6073e233`. The request builder at
`0x6074887d` sets type 3 and copies the operation word into the
request at offset 28. The offline probe runs the producer's packing
instructions and the request builder, then feeds the resulting bytes
to the image dispatcher. For both synthetic sizes, the builder
produces operation `0x0405`, a source width divided by four with the
original height, and fixed 512×512 output dimensions. This request
selects `0x607abe42`, which calls the secondary
dispatcher at `0x607ababc` and bypasses the primary Eterna RGB tail.
Synchronization and setup are modeled separately in the probe.

The type-3 producer has yet to be tied to a specific user action.
The outstanding links are normal JPEG capture, RAW Data Edit save,
and the playback image service's conversion of operation `0x1006`
into its low-level request.

## E-M10 Mark III v1.2 USB audio investigation

This was a read-only inspection of the same E130 stock image identified by
`inspect-mk3`. The observations below are from decoded partition 0, using
`0x60400020` as the base for MN10300 disassembly.

| Evidence | Observation |
|---|---|
| USB configuration descriptor dispatcher at `0x60faa06f` | The four builders at `0x60faa0dc`, `0x60faa2cc`, `0x60faa51b`, and `0x60faa8bc` reference Mass Storage (`0x08`), Still Imaging (`0x06`), and HID (`0x03`) interface templates. No USB Audio (`0x01`) interface template was found in these builders. The `0x0200` branch returns zero length. |
| Audio diagnostics at decoded offset `0xed2af8` | The block includes `usb_aud_in` and streaming diagnostics. This inspection did not establish a caller, endpoint direction, or a link to movie recording. USB endpoint directions are relative to the host. |
| PCM recorder connection state at `0x6102fd75` | A function references PCM recorder connection diagnostics and prepares a connection state. Model availability, the transport and the route into the movie audio encoder remain unverified. |
| Recording device diagnostic at `0x60adf200` | The routine selects status text for input values 0 through 3 (internal mic, external mic, general mic, IC recorder). The labels do not establish which inputs are physically available on E130. |

The [E-M10 Mark III manual](https://my.omsystem.com/consumer/manuals/cameras/E-M10_Mark_III_MANUAL_EN.pdf)
documents Storage, MTP and Print in the USB connection menu (pp. 125–126),
and built-in microphone sensitivity in the movie settings (p. 102).
It also states that camera controls are unavailable during the documented
computer connection.

The next hardware check is to capture the unmodified camera's USB
configuration with [USBView](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/usbview)
in Storage and MTP modes. A class `0x01`, subclass `0x02` interface with
an isochronous data OUT endpoint would show a standard USB audio stream
that a computer could send to the camera. Recording that stream into
video would still need a separate test. A directly attached USB microphone
would require the camera to operate as a USB host and provide or support
appropriate VBUS power. Neither host operation on the physical port nor
an audio input route into the movie encoder has been verified.
