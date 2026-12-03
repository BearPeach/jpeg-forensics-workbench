"""Generate deterministic teaching fixtures, run both carvers, and grade with known bytes."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from random import Random
import sys

from PIL import Image, ImageDraw, __version__ as pillow_version

from carve import analyze


SECTOR = 512
BLOCKS = 48
NAMES = ('ridge', 'tiles', 'rings')


def original(index, alternate=False):
    rng = Random(102 + index)
    width, height = [(96, 72), (88, 80), (112, 80)][index]
    mode = 'L' if index == 1 else 'RGB'
    picture = Image.new(mode, (width, height))
    pixels = []
    for y in range(height):
        for x in range(width):
            noise = rng.randrange(38)
            if index == 0:
                pixels.append(((2*x + noise) % 256, (3*y + noise) % 256,
                               (7*(x//8)*15 + (y//8)*31 + noise) % 256))
            elif index == 1:
                pixels.append((int((x//7 + y//6) % 2) * 170 + noise + x//3) % 256)
            else:
                radius = (x - width//2)**2 + (y - height//2)**2
                pixels.append(((radius//42 + noise) % 256, (3*x + 2*y) % 256,
                               (radius//25 + 2*noise) % 256))
    picture.putdata(pixels)
    if alternate:
        ImageDraw.Draw(picture).rectangle((width-8, height-8, width-1, height-1),
                                          fill=244 if mode == 'L' else (249, 15, 11))
    output = BytesIO()
    picture.save(output, format='JPEG', quality=83, progressive=False,
                 optimize=False, subsampling=0)
    return output.getvalue()


def build_case(case_id, pieces):
    rng = Random('fixture/' + case_id)
    disk = bytearray(rng.randrange(255) for _ in range(BLOCKS*SECTOR))
    ranges = []
    for sector, part in pieces:
        begin = sector * SECTOR
        end = begin + len(part)
        assert len(part) and end <= len(disk)
        assert all(end <= other_start or begin >= other_end for other_start, other_end in ranges)
        disk[begin:end] = part
        ranges.append([begin, end])
    return bytes(disk), ranges


def measure(disk, reference, baseline):
    report, candidates = analyze(disk, contiguous_only=baseline)
    assert len(report['headers']) == 1
    header = report['headers'][0]
    return {
        'attempts': header['attempts'], 'status': header['status'],
        'exact_found': reference in candidates.values(),
        'wrong_candidates': sum(data != reference for data in candidates.values()),
        'candidates': header['candidates'],
    }, candidates


def main(directory):
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise SystemExit('Use a new or empty experiment directory.')
    for name in ('sources', 'images', 'candidates'):
        (directory/name).mkdir(parents=True, exist_ok=True)
    sources = [original(i) for i in range(len(NAMES))]
    alt = original(0, alternate=True)
    assert alt[:2*SECTOR] == sources[0][:2*SECTOR] and alt != sources[0]
    (directory/'sources/ridge-alternate.jpg').write_bytes(alt)
    cases = []

    def test(case_id, index, pieces, true_piece_count, gap, expected, exact=True, modified=None):
        reference = sources[index]
        name = NAMES[index]
        disk, offsets = build_case(case_id, pieces)
        if modified:
            disk = bytearray(disk)
            disk[modified:modified+SECTOR] = b'\xff' * SECTOR
            disk = bytes(disk)
        disk_name = 'images/' + case_id + '.img'
        (directory/disk_name).write_bytes(disk)
        baseline, _ = measure(disk, reference, True)
        gap_result, files = measure(disk, reference, False)
        assert gap_result['status'] == expected, (case_id, gap_result)
        assert gap_result['exact_found'] == exact
        if true_piece_count > 1:
            assert baseline['status'] == 'none'
        else:
            assert baseline['status'] == 'unique' and baseline['exact_found']
        if case_id == 'ambiguous-tail':
            assert set(files.values()) == {reference, alt}
        for part_name, data in files.items():
            dest = directory/'candidates'/case_id
            dest.mkdir(exist_ok=True)
            (dest/part_name).write_bytes(data)
        cases.append({'id': case_id, 'fixture': disk_name, 'reference': 'sources/' + name + '.jpg',
                      'reference_bytes': len(reference), 'true_layout': offsets[:true_piece_count],
                      'alternate_tail': offsets[true_piece_count:], 'overwritten_offset': modified,
                      'gap_sectors': gap, 'image_sha256': sha256(disk).hexdigest(),
                      'reference_sha256': sha256(reference).hexdigest(),
                      'baseline': baseline, 'gap': gap_result})
        print(f"{case_id:18} {baseline['attempts']:3} {baseline['status']:6} | "
              f"{gap_result['attempts']:3} {gap_result['status']:9} "
              f"exact={gap_result['exact_found']} other={gap_result['wrong_candidates']}")

    for i, (name, source) in enumerate(zip(NAMES, sources)):
        (directory/f'sources/{name}.jpg').write_bytes(source)
        cut = [2, 1, 3][i] * SECTOR
        assert cut < len(source) and len(source) - cut <= 12 * SECTOR
        head, tail = source[:cut], source[cut:]
        test(name+'-contig', i, [(3, source)], 1, 0, 'unique')
        gap = [1, 4, 8][i]
        test(name+'-forward', i, [(3, head), (3+cut//SECTOR+gap, tail)], 2, gap, 'unique')
        reverse_gap = [2, 5, 9][i]
        head_lba = 3+(len(tail)+SECTOR-1)//SECTOR+reverse_gap
        test(name+'-reverse', i, [(head_lba, head), (3, tail)], 2, reverse_gap, 'unique')

    head, tail = sources[0][:2*SECTOR], sources[0][2*SECTOR:]
    test('overwritten', 0, [(3, head), (9, tail)], 2, 4, 'none', exact=False, modified=9*SECTOR)
    test('three-runs', 0, [(3, head), (9, tail[:SECTOR]), (14, tail[SECTOR:])],
         3, [4, 4], 'unique', exact=False)
    test('ambiguous-tail', 0, [(3, head), (9, tail), (29, alt[2*SECTOR:])], 2, 4, 'ambiguous')
    results = {'sector_size': SECTOR, 'sectors_per_image': BLOCKS, 'max_fragment_sectors': 12,
               'python_version': sys.version.split()[0], 'pillow_version': pillow_version,
               'cases': cases}
    (directory/'results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python run_lab.py NEW_OUTPUT_DIRECTORY')
    main(Path(sys.argv[1]))
