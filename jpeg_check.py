"""Validate our lab profile: single-scan, 8-bit baseline JPEG without restarts."""

from io import BytesIO
from math import ceil
from struct import unpack_from

from PIL import Image


def require(condition):
    if not condition:
        raise ValueError("Unsupported or malformed JPEG")


def huffman_tables(payload, tables):
    at = 0
    while at < len(payload):
        key = payload[at]
        counts = payload[at + 1:at + 17]
        require(len(counts) == 16 and key >> 4 in (0, 1) and key & 15 <= 3)
        at += 17
        table = {}
        code = 0
        for bits, count in enumerate(counts, 1):
            require(code + count < (1 << bits) and at + count <= len(payload))
            for symbol in payload[at:at + count]:
                table[bits, code] = symbol
                code += 1
            at += count
            code <<= 1
        require(table)
        tables[key] = table


def validate_scan(raw, blocks_per_mcu, mcu_count):
    # FF00 is a literal FF inside the entropy-coded scan. Other FF starts a marker.
    require(b'\xff' not in raw.replace(b'\xff\x00', b''))
    data = raw.replace(b'\xff\x00', b'\xff')
    bit = 0

    def symbol(table):
        nonlocal bit
        code = 0
        for length in range(1, 17):
            value = (data[bit // 8] >> (7 - bit % 8)) & 1
            bit += 1
            code = code * 2 + value
            if (length, code) in table:
                return table[length, code]
        raise ValueError("No Huffman code")

    for _ in range(mcu_count):
        for dc, ac in blocks_per_mcu:
            size = symbol(dc)
            require(size <= 11)
            bit += size
            coefficient = 1
            while coefficient < 64:
                value = symbol(ac)
                if value == 0:
                    break
                if value == 0xF0:
                    coefficient += 16
                else:
                    run, size = divmod(value, 16)
                    require(1 <= size <= 10)
                    coefficient += run + 1
                    bit += size
                require(coefficient <= 64)
    unused = len(data) * 8 - bit
    require(0 <= unused <= 7)
    mask = (1 << unused) - 1
    require(not unused or data[-1] & mask == mask)


def profile_check(jpeg):
    require(jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9'))
    at = 2
    components = {}
    quantizers = set()
    tables = {}
    while at < len(jpeg) - 2:
        require(jpeg[at] == 255)
        while jpeg[at] == 255:
            at += 1
        marker = jpeg[at]
        size, = unpack_from('>H', jpeg, at + 1)
        require(size >= 2 and at + 1 + size <= len(jpeg) - 2)
        value = jpeg[at + 3:at + 1 + size]
        at += 1 + size
        if marker == 0xDB:  # 8-bit DQT
            require(value and len(value) % 65 == 0)
            for i in range(0, len(value), 65):
                require(value[i] <= 3 and 0 not in value[i+1:i+65])
                quantizers.add(value[i])
        elif marker == 0xC4:
            huffman_tables(value, tables)
        elif marker == 0xC0:
            require(not components and len(value) >= 6)
            depth, height, width, count = unpack_from('>BHHB', value)
            require(depth == 8 and count in (1, 3) and len(value) == 6 + 3 * count)
            require(width and height and width * height <= 4_000_000)
            for i in range(6, len(value), 3):
                cid, sampling, quantizer = value[i:i+3]
                h, v = divmod(sampling, 16)
                require(1 <= h <= 4 and 1 <= v <= 4 and cid not in components)
                components[cid] = (h, v, quantizer)
        elif marker == 0xDA:
            count = len(components)
            require(count and value[0] == count and len(value) == 4 + 2 * count)
            require(value[-3:] == bytes((0, 63, 0)))
            scan_ids = value[1:1+2*count:2]
            require(set(scan_ids) == set(components))
            blocks = []
            for i, cid in enumerate(scan_ids):
                dc, ac = divmod(value[2 + 2*i], 16)
                h, v, q = components[cid]
                require(q in quantizers)
                blocks.extend([(tables[dc], tables[16+ac])] * (h*v if count > 1 else 1))
            require(len(blocks) <= 10)
            max_h = max(c[0] for c in components.values()) if count > 1 else 1
            max_v = max(c[1] for c in components.values()) if count > 1 else 1
            mcus = ceil(width / (8*max_h)) * ceil(height / (8*max_v))
            validate_scan(jpeg[at:-2], blocks, mcus)
            return
        elif marker == 0xDD:
            require(value == b'\x00\x00')
        else:
            require(0xE0 <= marker <= 0xEF or marker == 0xFE)
    raise ValueError("No baseline scan")


def accepted(jpeg):
    from struct import error as StructError
    try:
        profile_check(jpeg)
        with Image.open(BytesIO(jpeg)) as picture:
            picture.load()
        return True
    except (ValueError, IndexError, KeyError, OSError, StructError):
        return False
