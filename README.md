# OMD Add-on Firmware

An unofficial project that adapts selected tools and ideas from Meghnus's
`om10mi-mods` for the **Olympus OM-D E-M10 Mark III**. The current development
target is model **E130** with official firmware **v1.2**.
[Upstream project](https://github.com/Meghnus/om10mi-mods)

## Downloads

| Download | Status |
| --- | --- |
| Mark III add-on firmware | No flashable build or GitHub Release is available yet. [Releases](https://github.com/pongallery/OMD-Add-on-Firmware/releases) |
| Mark III inspection tool | Available as Python source. [Download source ZIP](https://github.com/pongallery/OMD-Add-on-Firmware/archive/refs/heads/main.zip) |
| Official Mark III firmware | See the manufacturer's update instructions. [OM SYSTEM support](https://learnandsupport.getolympus.com/support/e-m10-mark-iii) |

## Changes compared with stock firmware

**On-camera changes released so far: none.** Film looks, per-colour editing,
and a longer video recording limit are candidates for future investigation.

The current addition is a read-only computer tool. It checks a local copy of
the Mark III v1.2 update against reference hashes, validates partition
checksums, and verifies that decoding and re-encoding preserves the original
partition bytes. Tests passed with synthetic files. Testing with the official
update file and on camera is pending.
[Development notes](docs/DEVELOPMENT.md#e-m10-mark-iii-v12-stock-inspection)

Use Python 3.10 or newer to inspect a local firmware file:

```sh
python om10mi.py inspect-mk3 /path/to/OLY_E_130_1200_0000_0000.BIN
```

## Upstream and licensing

The source tree includes an upstream snapshot for development reference.
The original releases, installation guides, and version history apply to the
**E-M10 Mark I**. [Original project and documentation](https://github.com/Meghnus/om10mi-mods)

[Code license](LICENSE) · [Patch data license](LICENSE-DATA) · [Credits and notices](NOTICE)
