# OMD Add-on Firmware

An unofficial project that adapts selected tools and ideas from Meghnus's
`om10mi-mods` for the **Olympus OM-D E-M10 Mark III**. The current development
target is model **E130** with official firmware **v1.2**.
[Upstream project](https://github.com/Meghnus/om10mi-mods)

## Downloads

| Download | Status |
| --- | --- |
| Mark III tools and experimental tone builders | [Download source ZIP](https://github.com/pongallery/OMD-Add-on-Firmware/archive/refs/heads/main.zip). Builds an experimental image from a local stock file. |
| Stable firmware release | Pending. [Releases](https://github.com/pongallery/OMD-Add-on-Firmware/releases) |
| Official Mark III firmware | See the manufacturer's update instructions. [OM SYSTEM support](https://learnandsupport.getolympus.com/support/e-m10-mark-iii) |

## Changes compared with stock firmware

The experimental **Soft Tone** build changes the luma table associated with
Muted. It raises shadow values and lowers highlight values by up to 20 levels
on a 10-bit scale while preserving the black and white endpoints. Camera
behavior needs a controlled before-and-after test. In one field report, the
update lamp blinked rapidly and the camera was able to take a photo afterward.
Recovery from a failed boot remains unverified. The separate **Eterna Tone**
experiment ports the upstream v94 Eterna luma table to a table selected by
Muted at its default contrast setting. One body captured JPEGs after installation. [Eterna Tone build instructions](docs/DEVELOPMENT.md#e-m10-mark-iii-eterna-tone-experiment)
[Development notes](docs/DEVELOPMENT.md#e-m10-mark-iii-v12-stock-inspection)

With Python 3.10 or newer and a local E130 v1.2 stock update file, run:

```sh
python om10mi.py inspect-mk3 /path/to/OLY_E_130_1200_0000_0000.BIN
python om10mi.py build-mk3 /path/to/OLY_E_130_1200_0000_0000.BIN
```

The default build writes `out/E130-v1.2-soft-tone-test.BIN`.
Use `python om10mi.py verify-mk3 out/E130-v1.2-soft-tone-test.BIN` to check
the saved file against the published SHA-256. The same command identifies
the official E130 v1.2 and experimental Eterna Tone images from a local file.
The stock update and generated image stay on your computer. Confirm a
Mark III-specific update and recovery procedure before attempting a camera test.

## Upstream and licensing

The source tree includes an upstream snapshot for development reference.
The original releases, installation guides, and version history apply to the
**E-M10 Mark I**. [Original project and documentation](https://github.com/Meghnus/om10mi-mods)

[Code license](LICENSE) · [Patch data license](LICENSE-DATA) · [Credits and notices](NOTICE)
