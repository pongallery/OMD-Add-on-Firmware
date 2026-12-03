#!/usr/bin/env python3
"""Exercise E130 color routines with synthetic inputs in an external MN10300 simulator."""

import argparse
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import om10mi
from looktool.lookbuild import composed, slots88

BASE = 0x60400020
REQUEST = 0x18000000
RESULT = 0x18002000
DISPATCH_TAIL = 0x607abab4
PROTOTYPE = 0x60932c00  # Placement for the simulator only.
PROTOTYPE_TABLE = 0x60932d00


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
        return self.select_packed_tone(bytes(request))

    def select_packed_tone(self, request):
        regions = [
            self.firmware("selector", 0x607aab97, 0x607aafe2),
            self.firmware("selector operation check", 0x607afc12, 0x607afc42),
            self.firmware("mode bias", 0x608dd8b4, 0x608dd8ba, "r"),
            self.simulator.Region("request", REQUEST, request),
            self.simulator.Region("selector flag", RESULT, bytes(4), "rw"),
        ]
        result = self.call(0x607aab97, 0xf0, 24, regions, dict(a0=REQUEST, a1=RESULT))
        return result["registers"]["a0"]

    def pack_primary_settings(self, mode, contrast, adjustment, image_kind, *, descriptor=None):
        # The native wrapper writes the request inside the source object, at
        # offset 10436. That region starts zeroed to model the memset call.
        state = bytearray(12316)
        struct.pack_into("<H", state, 14, mode)
        struct.pack_into("<bB", state, 36 + 4751, contrast, adjustment)
        state[36 + 4759] = image_kind
        if descriptor is not None:
            if len(descriptor) != 64:
                raise ValueError("The image job descriptor must contain 64 bytes")
            state[36:100] = descriptor
            state[30] = 1
            state = self.select_image_job_callback(state)
        regions = [
            self.firmware("settings wrapper", 0x6075d421, 0x6075d431),
            self.firmware("primary settings builder", 0x6075cd46, 0x6075d0d5),
            self.firmware("optional settings pointers", 0x6075df82, 0x6075dfe0),
            self.simulator.Region("synthetic image job", REQUEST, bytes(state), "rw", True),
            self.simulator.Region("modeled request clearing", 0x4700112c, b"\xdf\xa0\x08", "rx"),
        ]
        if descriptor is None:
            result = self.call(0x6075d421, 0x20, 8, regions, dict(a0=REQUEST, d0=0))
            request_address = result["registers"]["a0"]
        else:
            regions.extend([
                self.firmware("selected image job callback", 0x6077114e, 0x60771197),
                self.firmware("image job callback worker", 0x60771dab, 0x60771de4),
                self.firmware("image job preparation and descriptor copy", 0x607713d2, 0x60771423),
                self.firmware("image job settings selection", 0x60771197, 0x6077123f),
                self.simulator.Region("modeled scratch reservation", 0x6075871d, b"\x00\xdf\xf0\x18", "rx"),
                self.simulator.Region("modeled absent saved descriptor", 0x60758971, b"\x80\x30\xdf\x80\x04", "rx"),
            ])
            callback = struct.unpack_from("<I", state, 10056)[0]
            result = self.call(callback, 0, 0, regions, dict(a0=REQUEST), stop=0x60771423)
            # The copy starts at request offset 20 and advances by the descriptor length.
            request_address = result["registers"]["a0"] - 20 - len(descriptor)
        if request_address != REQUEST + 10436:
            raise RuntimeError("Settings wrapper returned a different request address")
        packed = capture(result, "synthetic image job")[10436:10436 + 1872]
        if descriptor is not None and packed[20:84] != descriptor:
            raise RuntimeError("The stock job preparation changed bytes in the copied descriptor")
        return packed

    def select_image_job_callback(self, state):
        regions = [
            self.firmware("image job callback setup", 0x60771076, 0x6077114e),
            self.simulator.Region("synthetic image job", REQUEST, bytes(state), "rw", True),
        ]
        result = self.call(0x60771076, 0xb0, 16, regions, dict(a0=REQUEST))
        configured = capture(result, "synthetic image job")
        callback = struct.unpack_from("<I", configured, 10056)[0]
        callback_count = struct.unpack_from("<H", configured, 10386)[0]
        if (callback, callback_count) != (0x6077114e, 1):
            raise RuntimeError("The image job selector chose an unexpected callback sequence")
        return configured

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
        return self.write_rgb(bytes(request), destination)

    def write_rgb(self, request, destination):
        initial = bytes([0x5a]) * 384
        stop = 0x6074ec2f
        regions = [
            self.firmware("writer", 0x6074ebe6, stop + 1),
            self.simulator.Region("request", REQUEST, bytes(request)),
            self.simulator.Region("mock output registers", destination, initial, "rw", True),
        ]
        result = self.call(0x6074ebe6, 0xf0, 24, regions, dict(a0=destination, a1=REQUEST), stop=stop)
        return capture(result, "mock output registers")[192:384]

    def select_load_window(self):
        regions = [
            self.firmware("load-number selector", 0x60422899, 0x6042292f),
            self.firmware("load-number table", 0x604233a4, 0x604233c8, "r"),
            self.firmware("load descriptor", 0x60405f28, 0x60405f34, "r"),
            self.firmware("address alias conversion", 0x60444cd6, 0x60444d1a),
        ]
        result = self.call(0x604228f6, 0xf0, 24, regions, dict(d0=2), stop=0x6042292e)
        registers = result["registers"]
        return tuple(registers[name] for name in ("a0", "a1", "d0", "d1"))

    def playback_raw_request(self, width, height, conversion_kind):
        # Start at the native RAW-to-YCbCr worker. The allocation buffer is zeroed,
        # and the setup and diagnostic services are modeled as successful returns.
        sim = self.simulator
        inputs = struct.pack("<I6H", 0x18123000, 7, width, height, width, height, conversion_kind)
        allocate = b"\xfc\xdc" + struct.pack("<I", RESULT) + b"\xdf\x00\x04"
        regions = [
            self.firmware("playback RAW worker", 0x60fbfb71, 0x60fbfbf0),
            self.firmware("image service number", 0x60420eb2, 0x60420eb4, "r"),
            sim.Region("synthetic playback input", REQUEST, inputs),
            sim.Region("allocated message", RESULT, bytes(124), "rw", True),
            sim.Region("modeled allocation", 0x604022f9, allocate, "rx"),
            sim.Region("modeled begin log", 0x60fb08ea, b"\xdf\x00\x04", "rx"),
            sim.Region("modeled image setup", 0x607d1ce1, b"\xdf\x80\x14", "rx"),
            sim.Region("modeled buffer clearing", 0x4700112c, b"\xdf\xa0\x08", "rx"),
            sim.Region("modeled message log", 0x616ecd62, b"\xdf\xf0\x18", "rx"),
        ]
        result = self.call(0x60fbfb71, 0xb0, 16, regions, dict(a0=REQUEST), stop=0x60fbfbef)
        message = capture(result, "allocated message")
        registers = result["registers"]
        return registers["d0"], registers["d1"], registers["a0"], message

    def select_task_handler(self, request_type, destination, *, follow_type4=False,
                            existing_parameters=False):
        context = bytearray(200)
        struct.pack_into("<II", context, 4, RESULT, RESULT + 0x1000)
        struct.pack_into("<I", context, 196, 1 if existing_parameters else 0)
        request = bytearray(32)
        request[16] = request_type
        output = bytes([0x5a]) * 0x2500
        regions = [
            self.firmware("task dispatch and initialization", 0x607421d9, 0x607422d7),
            self.firmware("task handlers", 0x608c43ec, 0x608c4438, "r"),
            self.simulator.Region("job context", REQUEST, bytes(context)),
            self.simulator.Region("image request", RESULT, bytes(request)),
            self.simulator.Region("task output", RESULT + 0x1000, output, "rw", True),
        ]
        if follow_type4:
            regions.extend([
                self.firmware("type 4 handler", 0x607424b5, 0x607424f6),
                self.firmware("image request dispatcher", 0x607a5dca, 0x607a5e3a),
                self.simulator.Region("modeled setup return", 0x60748f50, b"\xdf\xb0\x10", "rx"),
                self.simulator.Region("modeled prepare return", 0x607432c0, b"\xdf\x20\x08", "rx"),
            ])
        result = self.call(0x607421d9, 0xa0, 72, regions, dict(a0=REQUEST), stop=destination)

        expected = bytearray(output)
        cleared_words = [0, 4, 44, 48, 88, 92, 96, 144, *range(212, 337, 4)]
        cleared_words += [9068 + offset for offset in (32, 36, 40, 44, 48, 96, 188, 236, 248)]
        for offset in cleared_words:
            struct.pack_into("<I", expected, offset, 0)
        if capture(result, "task output") != expected:
            raise RuntimeError("Task initialization differs from the expected request writes")

    def build_type3_request(self, width, height):
        # Start at the producer's packing block with a synthetic device state.
        state = bytearray(32)
        struct.pack_into("<II", state, 12, 0x18123000, width)
        struct.pack_into("<H", state, 2, height)
        struct.pack_into("<I", state, 28, 0x18234000)
        regions = [
            self.firmware("image conversion input packing", 0x60741222, 0x607412b0),
            self.simulator.Region("synthetic conversion state", REQUEST, bytes(state)),
            self.simulator.Region("packed conversion input", RESULT, bytes(144), "rw", True),
            self.simulator.Region("modeled synchronization", 0x60741780, b"\xdf\x00\x04", "rx"),
        ]
        result = self.call(0x60741222, 0xb0, 164, regions,
                           dict(d2=RESULT, a3=REQUEST), stop=0x607412b0)
        packed = capture(result, "packed conversion input")

        output = RESULT + 0x1000
        regions = [
            self.firmware("type 3 request builder", 0x6074887d, 0x6074895f),
            self.simulator.Region("packed conversion input", REQUEST, packed),
            self.simulator.Region("task context", RESULT, bytes(204), "rw", True),
            self.simulator.Region("built request", output, bytes(704), "rw", True),
            self.simulator.Region("modeled setup", 0x6074d4c7, b"\xdf\x30\x10", "rx"),
        ]
        result = self.call(0x6074887d, 0xf0, 32, regions, dict(a0=REQUEST, a1=RESULT, d0=output))
        context = capture(result, "task context")
        if struct.unpack_from("<I", context, 4)[0] != output:
            raise RuntimeError("Type 3 producer did not attach the built request to the task")
        return capture(result, "built request")

    def select_request_route(self, request_type, operation_word, destination):
        request = bytearray(32)
        request[16] = request_type
        struct.pack_into("<H", request, 28, operation_word)
        self.follow_request_route(bytes(request), destination)

    def follow_request_route(self, request, destination):
        context = bytearray(8)
        struct.pack_into("<I", context, 4, RESULT)
        regions = [
            self.firmware("image request dispatcher", 0x607a5dca, 0x607a5e3a),
            self.simulator.Region("job context", REQUEST, bytes(context)),
            self.simulator.Region("image request", RESULT, request),
        ]
        self.call(0x607a5dca, 0x20, 8, regions, dict(a0=REQUEST), stop=destination)

    def prepare_primary_task(self, settings, expected_output_offset):
        settings_address = REQUEST + 0x1000
        regions = [
            self.firmware("native task setup", 0x6074cefa, 0x6074d233),
            self.firmware("task setup branches", 0x608c468c, 0x608c46d0, "r"),
            self.firmware("output descriptor selection", 0x6074d502, 0x6074d56e),
            self.firmware("request preparation flags", 0x607afa78, 0x607afae7),
            self.simulator.Region("image settings", settings_address, settings),
            self.simulator.Region("task context", REQUEST, bytes(200), "rw", True),
            self.simulator.Region("modeled job handle", 0x60756d40, b"\x80\x01\xdf\xf0\x14", "rx"),
            self.simulator.Region("modeled setup acknowledgement", 0x6074c9b0, b"\x80\x01\xdf\x30\x0c", "rx"),
            self.simulator.Region("modeled buffer allocation", 0x607ac210,
                                  b"\xfc\xdc" + struct.pack("<I", RESULT) + b"\xdf\xf0\x24", "rx"),
            self.simulator.Region("modeled optional input", 0x60757c2e, b"\x00\xdf\x00\x00", "rx"),
        ]
        result = self.call(0x6074cefa, 0xf0, 40, regions, dict(a0=REQUEST, a1=settings_address))
        if result["registers"]["d0"] != 0:
            raise RuntimeError("Native primary task setup failed")
        context = capture(result, "task context")
        expected = (settings_address, RESULT, RESULT + 1692, RESULT + 5372,
                    RESULT + 6080, settings_address + 20)
        if struct.unpack_from("<6I", context, 4) != expected:
            raise RuntimeError("Native primary task setup produced unexpected buffer pointers")
        if struct.unpack_from("<I", context, 32)[0] != settings_address + expected_output_offset:
            raise RuntimeError("Native primary task setup did not select the fixture output descriptor")
        return context

    def trace_primary_task(self, packed, request_type, operation_word, image_kind, selector,
                           destination, *, preparation=0, output_flags=1, output_offset=916,
                           prototype=None):
        settings_address = REQUEST + 0x1000
        settings = bytearray(packed)
        struct.pack_into("<H", settings, 12, selector)
        settings[16] = request_type
        if operation_word is not None:
            struct.pack_into("<H", settings, 28, operation_word)
        struct.pack_into("<I", settings, 1640, preparation)
        struct.pack_into("<I", settings, 916, 0x18123000)
        settings[1807] = image_kind
        settings = bytes(settings)
        context = self.prepare_primary_task(settings, output_offset)

        # The dispatch path and its predicates execute native code. Model
        # external setup and the unrelated image-processing stages.
        stages = [
            (0x60748f50, 0xb0, 16), (0x607432c0, 0x20, 8),
            (0x607989d4, 0x00, 4), (0x60744728, 0xb0, 28),
            (0x607a6218, 0xf0, 80), (0x607a70c4, 0xf0, 28),
            (0x607a73bb, 0xf0, 24), (0x607a7815, 0xf0, 56),
            (0x607a7e9a, 0xf0, 84), (0x607a969e, 0xf0, 220),
            (0x607a8cc4, 0xf0, 100), (0x607aa00f, 0x30, 16),
            (0x607aaa69, 0xf0, 20), (0x607ab17a, 0xf0, 32),
            (0x607ab280, 0xf0, 72), (0x607ab8cf, 0xb0, 20),
        ]
        regions = [
            self.firmware("common image task", 0x607422dc, 0x6074237b),
            self.firmware("task descriptor checks", 0x6074268a, 0x6074278d),
            self.firmware("request preparation flags", 0x607afabc, 0x607afae7),
            self.firmware("pre-dispatch parameters", 0x60796ed4, 0x60796f78),
            self.firmware("image request dispatcher", 0x607a5dca, 0x607a5e3a),
            self.firmware("primary entry handlers", 0x607abd73, 0x607abdd0),
            self.firmware("primary dispatcher", 0x607aba0b, DISPATCH_TAIL),
            self.firmware("primary path predicate", 0x607a5ec0, 0x607a5ef0),
            self.simulator.Region("task context pointer", REQUEST, struct.pack("<I", REQUEST + 0x100)),
            self.simulator.Region("job context", REQUEST + 0x100, context, "rw"),
            self.simulator.Region("image settings with modeled descriptor fields", settings_address, settings),
            self.simulator.Region("prepared output flags", RESULT + 6080, struct.pack("<12xI", output_flags)),
            self.simulator.Region("output request", RESULT + 1692, blank_output_request(), "rw", True),
            *self.color_tail_regions(prototype),
        ]
        for address, mask, frame in stages:
            regions.append(self.simulator.Region(f"modeled stage at {address:#x}", address,
                                                 bytes((0xdf, mask, frame)), "rx"))
        result = self.call(0x607422dc, 0xb0, 16, regions, dict(a0=REQUEST), stop=destination)
        return capture(result, "output request")

    def color_tail_regions(self, prototype):
        regions = [
            self.firmware("original final stage", 0x607a8b8d, 0x607a8c09),
            self.firmware("original stage predicate", 0x607afc42, 0x607afc59),
        ]
        if prototype is None:
            regions.append(self.firmware("stock dispatcher tail", DISPATCH_TAIL, DISPATCH_TAIL + 8))
            return regions
        code, rgb = prototype
        jump = b"\xdc" + struct.pack("<i", PROTOTYPE - DISPATCH_TAIL)
        regions.extend([
            self.simulator.Region("prototype dispatcher tail", DISPATCH_TAIL, jump + b"\xff" * 3, "rx"),
            self.simulator.Region("prototype instructions", PROTOTYPE, code, "rx"),
            self.simulator.Region("Eterna RGB table", PROTOTYPE_TABLE, rgb),
            self.firmware("tone selector", 0x607aab97, 0x607aafe2),
            self.firmware("mode bias", 0x608dd8b4, 0x608dd8ba, "r"),
        ])
        return regions

    def dispatcher_tail(self, settings, code, rgb, *, patched):
        context = bytearray(64)
        struct.pack_into("<I", context, 4, REQUEST + 0x1000)
        struct.pack_into("<I", context, 12, RESULT)
        regions = [
            self.simulator.Region("job context", REQUEST, bytes(context)),
            self.simulator.Region("image settings", REQUEST + 0x1000, settings),
            self.simulator.Region("output request", RESULT, blank_output_request(), "rw", True),
            *self.color_tail_regions((code, rgb) if patched else None),
        ]
        registers = dict(a0=REQUEST, a1=0x11223344, a2=0x22334455, a3=0x33445566,
                         d0=0x44556677, d1=0x11223344, d2=0x22334455, d3=0x33445566)
        result = self.call(DISPATCH_TAIL, 0xf0, 40, regions, registers)
        return result["registers"], capture(result, "output request")


def assemble_prototype(prefix):
    source = Path(__file__).with_name("prototypes") / "e130_eterna_rgb.s"
    with tempfile.TemporaryDirectory() as folder:
        obj = Path(folder) / "prototype.o"
        binary = Path(folder) / "prototype.bin"
        subprocess.run([prefix + "as", "-o", str(obj), str(source)], check=True)
        subprocess.run([prefix + "objcopy", "-O", "binary", "-j", ".text",
                        str(obj), str(binary)], check=True)
        data = bytearray(binary.read_bytes())
        symbols = subprocess.check_output([prefix + "objdump", "-t", str(obj)], text=True)
        relocs = subprocess.check_output([prefix + "objdump", "-r", str(obj)], text=True)

    labels = {name: int(address, 16) for address, name in
              re.findall(r"^([0-9a-f]+).*?\s(done|copy_words)$", symbols, re.M)}
    branches = re.findall(
        r"^([0-9a-f]+)\s+R_MN10300_8\s+(done|copy_words)\+0x00000001$", relocs, re.M)
    if len(branches) != 4 or set(labels) != {"done", "copy_words"}:
        raise RuntimeError("Unexpected local branch layout in prototype object")
    for position, label in branches:
        offset = int(position, 16)
        if data[offset - 1:offset + 1] != b"\xc9\x00":
            raise RuntimeError("Prototype branch relocation does not point at a BNE")
        struct.pack_into("<b", data, offset, labels[label] + 1 - offset)
    for frame, destination in ((52, 0x607a8ba0), (24, 0x607aab97)):
        marker = b"\xdd\0\0\0\0\xf0" + bytes([frame])
        if data.count(marker) != 1:
            raise RuntimeError("Expected exactly one native call placeholder in prototype object")
        offset = data.index(marker)
        struct.pack_into("<i", data, offset + 1, destination - (PROTOTYPE + offset))
    if len(data) > PROTOTYPE_TABLE - PROTOTYPE:
        raise RuntimeError("Prototype exceeds its simulated code region")
    return bytes(data)


def check_prototype(probe, eterna, prefix):
    code = assemble_prototype(prefix)
    rgb = slots88.t3_words(eterna["t3"])
    registers = ("pc", "sp", "d0", "d1", "d2", "d3", "a0", "a1", "a2", "a3",
                 "psw", "mdr", "lir", "lar")
    for mode, contrast, override in [(3, 0, 0), (2, -1, 0), (3, -1, 0), (3, 0, 1), (4, 0, 0)]:
        settings = probe.pack_primary_settings(mode, contrast, override, 0)
        before, stock = probe.dispatcher_tail(settings, code, rgb, patched=False)
        after, candidate = probe.dispatcher_tail(settings, code, rgb, patched=True)
        if any(before[name] != after[name] for name in registers):
            raise RuntimeError("Prototype changed a register at the dispatcher return")

        use_eterna = (mode, contrast, override) == (3, 0, 0)
        expected = with_eterna_rgb(stock, rgb) if use_eterna else stock
        label = f"mode {mode}, contrast {contrast:+d}, override {override}"
        if candidate != expected:
            raise RuntimeError(f"Unexpected prototype request changes for {label}")
        for destination in (0x9f001000, 0x9f805000):
            expected_output = rgb if use_eterna else bytes([0x5a]) * 192
            if probe.write_rgb(candidate, destination) != expected_output:
                raise RuntimeError(f"Unexpected RGB output for {label} at {destination:#x}")
        print(f"Prototype {label}: {'Eterna RGB' if use_eterna else 'stock request'}")

    descriptor = bytearray(64)
    struct.pack_into("<I", descriptor, 0, 0x18123000)
    struct.pack_into("<H", descriptor, 8, 0x0100)
    struct.pack_into("<HH", descriptor, 16, 1920, 1440)
    descriptor[-1] = 0xa5
    for mode, contrast in [(3, 0), (3, -1), (2, 0)]:
        settings = probe.pack_primary_settings(mode, contrast, 0, 0, descriptor=bytes(descriptor))
        arguments = (settings, 0, None, 0, 0, 0x60742373)
        stock = probe.trace_primary_task(*arguments)
        candidate = probe.trace_primary_task(*arguments, prototype=(code, rgb))
        use_eterna = (mode, contrast) == (3, 0)
        expected = with_eterna_rgb(stock, rgb) if use_eterna else stock
        if candidate != expected:
            raise RuntimeError(f"Common image task produced unexpected data for mode {mode}, contrast {contrast:+d}")
        for destination in (0x9f001000, 0x9f805000):
            expected_output = rgb if use_eterna else probe.write_rgb(stock, destination)
            if probe.write_rgb(candidate, destination) != expected_output:
                raise RuntimeError(f"Common image task RGB differed at {destination:#x}")
        print(f"Copied descriptor, mode {mode}, contrast {contrast:+d}: verified both RGB output banks")


def blank_output_request():
    request = bytearray([0x55]) * 384
    struct.pack_into("<I", request, 4, 0x101000)
    return bytes(request)

def with_eterna_rgb(stock, rgb):
    expected = bytearray(stock)
    flags = struct.unpack_from("<I", expected, 4)[0] & ~0x1000
    struct.pack_into("<I", expected, 4, flags)
    expected[128:320] = rgb
    return bytes(expected)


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
    load = probe.select_load_window()
    if load != (0xa0681800, 0x80961800, 0x2b1800, 257):
        raise RuntimeError(f"Unexpected boot load arguments: {load!r}")
    virtual_start = load[0] - 0x40000000
    if not virtual_start <= PROTOTYPE < PROTOTYPE_TABLE + 192 <= virtual_start + load[2]:
        raise RuntimeError("RGB prototype extends beyond the selected boot load range")
    print(f"Boot load 2 covers {virtual_start:#010x} through {virtual_start + load[2]:#010x} (exclusive)")

    for width, height, conversion_kind, expected_flag in [(640, 480, 2, 1), (1920, 1440, 1, 0)]:
        service, submit_flag, buffer, message = probe.playback_raw_request(width, height, conversion_kind)
        expected = bytearray(124)
        struct.pack_into("<I", expected, 8, 0x18123000)
        struct.pack_into("<H", expected, 48, 0x1006)
        struct.pack_into("<HH", expected, 60, expected_flag, 7)
        struct.pack_into("<HH", expected, 70, width, height)
        struct.pack_into("<HH", expected, 78, width, height)
        if (service, submit_flag, buffer, message) != (0x4b, 16, RESULT, expected):
            raise RuntimeError(f"Unexpected playback RAW message for {width}x{height}")
        print(f"Playback RAW {width}x{height}: verified operation 0x1006, service 0x4b and message bytes")

    for request_type, destination in [
        (0, 0x607422d7), (3, 0x607425ea), (4, 0x607424b5),
        (6, 0x6074267e), (11, 0x60742499), (16, 0x60742673),
    ]:
        probe.select_task_handler(request_type, destination)
        print(f"Task dispatch type {request_type}: {destination:#010x}")
    probe.select_task_handler(4, 0x607abe5a, follow_type4=True)
    probe.select_task_handler(4, 0x607424f5, follow_type4=True, existing_parameters=True)
    print("Type 4 took the alternate route or reused existing parameters as requested")

    for request_type, operation, destination in [
        (0, 0x0100, 0x607abd73), (0, 0x0200, 0x607abda6),
        (16, 0x0100, 0x607abd73), (16, 0x0200, 0x607abda6),
        (3, 0x0300, 0x607abdd0), (3, 0x0304, 0x607abdee),
        (3, 0x0400, 0x607abe42), (4, 0x0100, 0x607abe5a),
        (0, 0x0300, None), (255, 0x0100, None),
    ]:
        probe.select_request_route(request_type, operation, destination)
        label = f"{destination:#010x}" if destination is not None else "return"
        print(f"Request dispatcher type {request_type}, operation {operation:#06x}: {label}")

    packed_muted = probe.pack_primary_settings(3, 0, 0, 0)
    for request_type in (0, 16):
        for operation in (0x0100, 0x0200):
            for image_kind, selector, expected_destination in [
                (0, 0xa200, DISPATCH_TAIL), (1, 0xa200, 0x607aba65),
                (2, 0xa600, 0x607aba65), (3, 0xa200, 0x607aba65),
                (3, 0, DISPATCH_TAIL), (4, 0xa600, DISPATCH_TAIL),
            ]:
                probe.trace_primary_task(packed_muted, request_type, operation, image_kind, selector,
                                         expected_destination)
    probe.trace_primary_task(packed_muted, 0, 0, 0, 0, 0x6074237b)
    probe.trace_primary_task(packed_muted, 0, 0x0100, 0, 0, 0x60742347,
                             preparation=1, output_flags=0)
    probe.trace_primary_task(packed_muted, 0, 0x0100, 0, 0, DISPATCH_TAIL, preparation=1)
    probe.trace_primary_task(packed_muted, 0, 0x0100, 0, 0, DISPATCH_TAIL,
                             preparation=0x01010101, output_offset=1252)
    print("Common image task: verified native buffer setup, both color paths and two early exits")

    for mode, contrast, adjustment, image_kind, expected_tone in [
        (3, 0, 0, 0, 0x608d74ae),
        (3, -1, 0, 1, 0x608d80ae),
        (2, -1, 0, 3, 0x608d74ae),
        (4, 0, 0, 2, 0x608d88ae),
        (3, 0, 1, 0, 0x608d8eae),
        (3, 0, 2, 0, 0x608d6eae),
    ]:
        request = probe.pack_primary_settings(mode, contrast, adjustment, image_kind)
        packed_mode, packed_selector = struct.unpack_from("<HH", request, 10)
        packed_contrast, packed_adjustment = struct.unpack_from("<bB", request, 1795)
        fields = (packed_mode, packed_selector, request[16], packed_contrast,
                  packed_adjustment, request[1807])
        if fields != (mode, 0, 0, contrast, adjustment, image_kind):
            raise RuntimeError(f"Unexpected primary settings fields: {fields!r}")
        if probe.select_packed_tone(request) != expected_tone:
            raise RuntimeError(f"Native packed settings selected an unexpected tone for mode {mode}")
        print(f"Native settings mode {mode}, contrast {contrast:+d}: verified packing and tone selection")

    for width, height in [(640, 480), (1920, 1440)]:
        request = probe.build_type3_request(width, height)
        operation = struct.unpack_from("<H", request, 28)[0]
        source_width, source_height, target_width, target_height = struct.unpack_from("<4H", request, 32)
        actual = (request[16], operation, source_width, source_height, target_width, target_height)
        expected = (3, 0x0405, width // 4, height, 512, 512)
        if actual != expected:
            raise RuntimeError(f"Unexpected type 3 request for {width}x{height}: {actual!r}")
        probe.follow_request_route(request, 0x607abe42)
        print(f"Native type 3 producer {width}x{height}: operation {operation:#06x} takes the secondary dispatcher")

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
    parser.add_argument("--prototype-tool-prefix",
                        help="optional cross-binutils prefix for the simulation-only RGB prototype")
    args = parser.parse_args()

    sys.path.insert(0, str(args.sim_tools.resolve()))
    import penf_emulator

    mark3 = om10mi.read_mk3_stock(args.mark3_stock)[0].plain()
    mark1 = om10mi.read_mark1_look_payload(args.mark1_stock)
    probe = Probe(penf_emulator, mark3)
    eterna = slots88.read_slot(mark1, 1)
    check(probe, eterna)
    if args.prototype_tool_prefix:
        check_prototype(probe, eterna, args.prototype_tool_prefix)
    print("Scoped native checks passed with synthetic requests. No firmware was written.")


if __name__ == "__main__":
    main()
