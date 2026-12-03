"""Read a raw image and carve sector-aligned single- or two-run baseline JPEGs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic

from jpeg_check import accepted


MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_MARKERS = 1024
MAX_MARKER_PAIRS = 4096
MAX_ATTEMPTS = 5000
MAX_TEST_BYTES = 32 * 1024 * 1024


class SearchLimit(ValueError):
    """The configured search cannot be completed under the resource budget."""


def possible_layouts(header, end, size, sector, limit, contiguous_only):
    run_bytes = sector * limit
    if header < end and end - header <= 2 * run_bytes:
        yield ((header, end),)
    if contiguous_only:
        return
    # A whole SOI and EOI must be present in their respective runs.
    first_tail_sector = max(0, (end - run_bytes + sector - 1) // sector)
    last_tail_sector = (end - 2) // sector
    for split in range(header + sector, min(size, header + run_bytes) + 1, sector):
        for tail_sector in range(first_tail_sector, last_tail_sector + 1):
            tail = tail_sector * sector
            if split < tail or end <= header:
                yield ((header, split), (tail, end))


def analyze(image, sector=512, limit=12, contiguous_only=False):
    # Search raw evidence only. The reference JPEG and its hash are never inputs.
    if sector < 2 or limit < 1:
        raise ValueError("Sector size must be >= 2 and the fragment limit must be positive.")
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise SearchLimit("镜像须为非空文件，大小最多 16 MiB。")
    if image.count(b'\xff\xd9') > MAX_MARKERS:
        raise SearchLimit("结束标记超过上限。请缩小镜像范围。")
    ends = [m.end() for m in re.finditer(b'\xff\xd9', image)]
    headers = [h for h in range(0, len(image), sector) if image[h:h+2] == b'\xff\xd8']
    if len(headers) > MAX_MARKERS or len(headers) * len(ends) > MAX_MARKER_PAIRS:
        raise SearchLimit("标记过密。请缩小镜像范围。")
    report = {'format_version': 1, 'image_bytes': len(image),
              'sector_size': sector, 'max_fragment_sectors': limit,
              'mode': 'contiguous' if contiguous_only else 'gap',
              'image_sha256': sha256(image).hexdigest(), 'headers': []}
    files = {}
    total_attempts = 0
    test_bytes = 0
    deadline = monotonic() + 30
    for header in headers:
        candidates = {}
        attempts = 0
        for end in ends:
            for ranges in possible_layouts(header, end, len(image), sector, limit, contiguous_only):
                attempts += 1
                total_attempts += 1
                test_bytes += sum(b-a for a, b in ranges)
                if total_attempts > MAX_ATTEMPTS or test_bytes > MAX_TEST_BYTES or monotonic() > deadline:
                    raise SearchLimit("搜索预算已用完。请减小片长上限或缩小镜像范围后重试。")
                payload = b''.join(image[a:b] for a, b in ranges)
                if accepted(payload):
                    candidates.setdefault(payload, []).append(ranges)
        verified = []
        for index, (payload, layouts) in enumerate(candidates.items(), 1):
            name = f'header-{header:08x}-candidate-{index}.jpg'
            files[name] = payload
            verified.append({'file': name, 'sha256': sha256(payload).hexdigest(),
                             'bytes': len(payload), 'layouts': layouts})
        status = 'none' if not verified else ('unique' if len(verified) == 1 else 'ambiguous')
        report['headers'].append({'offset': header, 'attempts': attempts,
                                  'status': status, 'candidates': verified})
    return report, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--out', type=Path, required=True, help='new or empty output directory')
    parser.add_argument('--sector-size', default=512, type=int)
    parser.add_argument('--max-fragment-sectors', default=12, type=int)
    parser.add_argument('--contiguous-only', action='store_true')
    args = parser.parse_args()
    if not args.image.is_file():
        parser.error('Input must be a regular image file.')
    if not 0 < args.image.stat().st_size <= MAX_IMAGE_BYTES:
        parser.error('Use a nonempty image of at most 16 MiB.')
    if not 2 <= args.sector_size <= 4096 or not 1 <= args.max_fragment_sectors <= 64:
        parser.error('Sector size must be 2–4096 and fragment limit 1–64.')
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error('Use a new or empty output directory to keep candidate files distinct.')
    try:
        report, files = analyze(args.image.read_bytes(), args.sector_size,
                                args.max_fragment_sectors, args.contiguous_only)
    except SearchLimit as error:
        parser.error(str(error))
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (args.out/name).write_bytes(data)
    (args.out/'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    for row in report['headers']:
        print(f"offset={row['offset']} checked={row['attempts']} status={row['status']} "
              f"distinct_payloads={len(row['candidates'])}")


if __name__ == '__main__':
    main()
