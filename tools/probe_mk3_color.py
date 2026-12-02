#!/usr/bin/env python3
"""Exercise E130 color routines with synthetic inputs in an external MN10300 simulator."""

import argparse
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import om10mi
from looktool.lookbuild import composed, slots88

BASE = 0x60400020
REQUEST = 0x18000000
RESULT = 0x18002000


class Probe:
    def __init__(self, simulator, image):
        self.simulator = simulator
        self.image = image

    def firmware(self, name, start, end, permissions="rx"):
        return self.simulator.Region(name, start, self.image[start - BASE:end - BASE], permissions)

    def call(self, address, mask, frame, regions, registers, *, stop=None):
        sim = self.simulator
        caller = b"\xdd" + struct.pack("<iBB", address - sim.WRAPPER, mask, frame)
        regions = [
            sim.Region("caller", sim.WRAPPER, caller, "rx"),
            sim.Region("stack", sim.STACK, bytes(0x1100), "rw"),
            *regions,
        ]
        registers = dict(pc=sim.WRAPPER, sp=sim.INITIAL_SP, **registers)
        stop = sim.WRAPPER + len(caller) if stop is None else stop
        result = sim.execute(regions, registers, stop, limit=4000)
        if result["registers"]["pc"] != stop or result["fault"]:
            raise RuntimeError(f"Firmware call {address:#x} failed to reach {stop:#x}: {result['fault']}")
        return result

    def select_tone(self, mode, adjustment):
        request = bytearray(2048)
        struct.pack_into("<H", request, 10, mode)
        struct.pack_into("<b", request, 1795, adjustment)
        regions = [
            self.firmware("selector", 0x607aab97, 0x607aafe2),
            self.firmware("mode bias", 0x608dd8b4, 0x608dd8ba, "r"),
            self.simulator.Region("request", REQUEST, bytes(request)),
            self.simulator.Region("selector flag", RESULT, bytes(4), "rw"),
        ]
        result = self.call(0x607aab97, 0xf0, 24, regions, dict(a0=REQUEST, a1=RESULT))
        return result["registers"]["a0"]

    def normalize(self, coefficients):
        regions = [
            self.firmware("normalizer", 0x607a7def, 0x607a7e62),
            self.simulator.Region("matrix", REQUEST, struct.pack("<9h", *coefficients)),
            self.simulator.Region("normalized matrix", RESULT, bytes(32), "rw", True),
        ]
        result = self.call(0x607a7def, 0xb0, 12, regions, dict(a0=RESULT, a1=REQUEST))
        return struct.unpack_from("<9h", capture(result, "normalized matrix"))

    def rgb_output(self, rgb, control, destination):
        request = bytearray(384)
        struct.pack_into("<I", request, 4, control)
        request[128:320] = rgb
        initial = bytes([0x5a]) * 384
        stop = 0x6074ec2f
        regions = [
            self.firmware("writer", 0x6074ebe6, stop + 1),
            self.simulator.Region("request", REQUEST, bytes(request)),
            self.simulator.Region("mock output registers", destination, initial, "rw", True),
        ]
        result = self.call(0x6074ebe6, 0xf0, 24, regions, dict(a0=destination, a1=REQUEST), stop=stop)
        return capture(result, "mock output registers")[192:384]


def capture(result, name):
    return next(bytes.fromhex(region["hex"]) for region in result["memory"] if region["name"] == name)


def expected_matrix(coefficients):
    matrix = list(coefficients)
    matrix[1] &= ~1
    matrix[0] = 128 - matrix[1] - matrix[2]
    if (matrix[3] + matrix[5]) & 1:
        matrix[3] &= ~1
        matrix[5] &= ~1
    matrix[4] = 128 - matrix[3] - matrix[5]
    matrix[7] &= ~1
    matrix[8] = 128 - matrix[6] - matrix[7]
    return tuple(matrix)


def check(probe, eterna):
    for mode, adjustment, expected in [
        (3, 0, 0x608d74ae), (3, -1, 0x608d80ae),
        (2, -1, 0x608d74ae), (4, 0, 0x608d88ae),
    ]:
        actual = probe.select_tone(mode, adjustment)
        if actual != expected:
            raise RuntimeError(f"Mode {mode}, adjustment {adjustment}: expected {expected:#x}, got {actual:#x}")
        print(f"Tone selector mode {mode}, adjustment {adjustment:+d}: {actual:#010x}")

    for calibration in [
        composed.A_STOCK,
        [223, -90, -5, -27, 174, -18, 10, -52, 170],
        [223, -90, -5, -27, 174, -19, 10, -52, 170],
    ]:
        adjusted = composed.compose(eterna["L16"], calibration)
        if probe.normalize(calibration) != expected_matrix(calibration):
            raise RuntimeError("Stock matrix normalization differs from the E130 arithmetic")
        actual = probe.normalize(adjusted)
        if actual != expected_matrix(adjusted) or actual == expected_matrix(calibration):
            raise RuntimeError("Eterna matrix normalization failed")
    print("Native matrix normalizer passed the original and composed inputs for all three fixtures")

    rgb = slots88.t3_words(eterna["t3"])
    for address in (0x9f001000, 0x9f805000):
        if probe.rgb_output(rgb, 0, address) != rgb:
            raise RuntimeError(f"RGB writer failed to copy the Eterna bytes to {address:#x}")
        if probe.rgb_output(rgb, 0x1000, address) != bytes([0x5a]) * 192:
            raise RuntimeError(f"RGB writer changed the disabled output at {address:#x}")
        print(f"RGB writer {address:#010x}: active and disabled paths passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mark3_stock")
    parser.add_argument("mark1_stock")
    parser.add_argument("--sim-tools", required=True, type=Path,
                        help="tools directory in a local fishcu/oly_fw_analysis checkout with the simulator built")
    args = parser.parse_args()

    sys.path.insert(0, str(args.sim_tools.resolve()))
    import penf_emulator

    mark3 = om10mi.read_mk3_stock(args.mark3_stock)[0].plain()
    mark1 = om10mi.read_mark1_look_payload(args.mark1_stock)
    check(Probe(penf_emulator, mark3), slots88.read_slot(mark1, 1))
    print("Scoped native checks passed with synthetic requests. No firmware was written.")


if __name__ == "__main__":
    main()
