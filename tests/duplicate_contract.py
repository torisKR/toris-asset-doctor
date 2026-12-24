"""Black-box contract for optional exact-byte comparison, using real PNGs.

Run: python -B tests/duplicate_contract.py PATH_TO_RELEASE_BINARY
Uses only synthetic local fixtures and the existing stdlib test helpers.
"""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import zlib

sys.dont_write_bytecode = True
from json_contract import png, report, require, run


def text_chunk(image, value):
    # Insert legal tEXt after IHDR; image data and all pixel values stay intact.
    data = b'Comment\0' + value
    kind = b'tEXt'
    chunk = struct.pack('>I', len(data)) + kind + data
    chunk += struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return image[:33] + chunk + image[33:]


def snapshot(root):
    state = {}
    for path in root.rglob('*'):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            state[name] = ('link', path.readlink(), path.lstat().st_mtime_ns)
        elif path.is_file():
            state[name] = ('file', path.read_bytes(), path.stat().st_mtime_ns)
        else:
            state[name] = ('directory', path.stat().st_mtime_ns)
    return state


def report_v2(binary, cwd, args, code):
    wire = run(binary, cwd, args + ['--duplicates', '--json'], code)

    def no_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, ('duplicate JSON field', key))
            result[key] = value
        return result

    def no_nonfinite(value):
        raise AssertionError(f'unexpected non-finite JSON literal {value}')

    obj = json.loads(wire.decode('utf-8', 'strict'),
                     object_pairs_hook=no_duplicate_keys, parse_constant=no_nonfinite)
    require(set(obj) == {'schema_version', 'complete', 'entries_seen', 'assets',
                         'issues', 'duplicate_scan'}, obj)
    require(type(obj['schema_version']) is int and obj['schema_version'] == 2, obj)
    require(type(obj['complete']) is bool, obj)
    dup = obj['duplicate_scan']
    require(set(dup) == {'complete', 'groups', 'bytes_read', 'comparisons'}, dup)
    require(type(dup['complete']) is bool, dup)
    require(type(dup['bytes_read']) is int and 0 <= dup['bytes_read'] <= 64 * 1024**2, dup)
    require(type(dup['comparisons']) is int and 0 <= dup['comparisons'] <= 16384, dup)
    require(type(dup['groups']) is list, dup)
    for group in dup['groups']:
        require(set(group) == {'bytes_per_file', 'paths'}, group)
        require(type(group['bytes_per_file']) is int and group['bytes_per_file'] > 0, group)
        require(type(group['paths']) is list and len(group['paths']) > 1, group)
        require(group['paths'] == sorted(set(group['paths'])), group)
    if not dup['complete']:
        require(not obj['complete'] and dup['groups'] == [], obj)
    return wire, obj


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get('CARGO_TARGET_DIR', root / 'target'))
    default = target / 'release' / ('toris-asset-doctor.exe' if os.name == 'nt' else 'toris-asset-doctor')
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else default).resolve()

    image = png(3, 2)
    same_a = text_chunk(image, b'version-A')
    same_b = text_chunk(image, b'version-B')
    other = png(2, 1)
    require(same_a != same_b and len(same_a) == len(same_b), 'fixture metadata must differ at equal length')
    source = {
        'a/first.png': same_a,
        'copy/first.PNG': same_a,
        'z/last.png': same_a,
        'b/second.PNG': other,
        'z/other.png': other,
        'copy/same-pixels.png': same_b,
        'plain.png': image,
        'build/ignored.png': same_a,
        'ignored.txt': other,
    }
    expected = [
        {'bytes_per_file': len(same_a), 'paths': ['a/first.png', 'copy/first.PNG', 'z/last.png']},
        {'bytes_per_file': len(other), 'paths': ['b/second.PNG', 'z/other.png']},
    ]
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        reports = []
        for i, items in enumerate([list(source.items()), list(source.items())[::-1]]):
            project = base / f'project{i}'
            project.mkdir()
            for filename, content in items:
                path = project / filename
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(content)
            before = snapshot(project)
            wire_v1, old = report(binary, project, ['scan', '.', '--json'], 0)
            require(old['complete'] and old['issues'] == [], old)
            wire, new = report_v2(binary, project, ['scan', '.'], 1)
            duplicate = new['duplicate_scan']
            require(new['complete'] and duplicate['complete'], new)
            require(duplicate['groups'] == expected, duplicate)
            require(duplicate['comparisons'] >= 3, duplicate)
            # Each confirmed identical pair requires reading both complete files;
            # equal-pixel/unequal-byte comparisons can add to these counters.
            minimum = 2 * (2 * len(same_a) + len(other))
            require(duplicate['bytes_read'] >= minimum, duplicate)
            require(new['assets'] == old['assets'] and new['entries_seen'] == old['entries_seen'], (new, old))
            require(len(new['issues']) == 2 and all(
                issue['severity'] == 'warning' and issue['code'] == 'PNG_DUPLICATE_BYTES'
                for issue in new['issues']), new)
            require(run(binary, project, ['.', '--duplicates', '--json'], 1) == wire, 'bare ROOT alias differed')
            require(run(binary, project, ['scan', '.', '--json'], 0) == wire_v1, 'opt-in changed v1 subsequent scan')
            if i == 0:
                human = run(binary, project, ['scan', '.', '--duplicates'], 1).decode('utf-8')
                require('Exact-byte duplicate groups: 2.' in human and
                        'no files deleted' in human and 'same-pixels.png' not in human, human)
                require(all(path in human for group in expected for path in group['paths']), human)
            require(snapshot(project) == before, 'comparison changed a file')
            reports.append(wire)
        require(reports[0] == reports[1], 'creation order changed comparison JSON')

        project = base / 'project0'
        # Both malformed copies must remain header warnings, not valid duplicates.
        for name in ('broken-a.png', 'broken-b.png'):
            (project / name).write_bytes(b'not a PNG')
        if os.name != 'nt':
            # No symlink is followed, even if its target is one of the exact matches.
            (project / 'link.png').symlink_to(project / 'a/first.png')
        mixed_before = snapshot(project)
        _, mixed = report_v2(binary, project, ['scan', '.'], 1)
        require(mixed['complete'] and mixed['duplicate_scan']['groups'] == expected, mixed)
        codes = [issue['code'] for issue in mixed['issues']]
        require(codes.count('PNG_HEADER_INVALID') == 2 and codes.count('PNG_DUPLICATE_BYTES') == 2, mixed)
        if os.name != 'nt':
            require(codes.count('SYMLINK_SKIPPED') == 1, mixed)
        require(snapshot(project) == mixed_before, 'mixed comparison changed a file')

        # The inventory must already contain an exact pair when a later directory
        # hits the cap. This proves suppression is not a vacuous empty-input check.
        limited = base / 'limited'
        (limited / 'z').mkdir(parents=True)
        (limited / 'a.png').write_bytes(same_a)
        (limited / 'b.png').write_bytes(same_a)
        (limited / 'z' / 'extra.txt').write_bytes(b'cap sentinel')
        _, full = report_v2(binary, limited, ['scan', '.'], 1)
        require(full['duplicate_scan']['groups'] == [
            {'bytes_per_file': len(same_a), 'paths': ['a.png', 'b.png']}], full)
        _, capped = report_v2(binary, limited, ['scan', '.', '--max-entries', '3'], 2)
        require([a['path'] for a in capped['assets']] == ['a.png', 'b.png'], capped)
        require(not capped['complete'] and capped['duplicate_scan'] == {
            'complete': False, 'groups': [], 'bytes_read': 0, 'comparisons': 0}, capped)
        require(any(i['code'] == 'SCAN_ENTRY_LIMIT' for i in capped['issues']), capped)
        require(not any(i['code'] == 'PNG_DUPLICATE_BYTES' for i in capped['issues']), capped)
        human = run(binary, limited, ['scan', '.', '--duplicates', '--max-entries', '3'], 2).decode('utf-8')
        require('no duplicate groups reported' in human and 'Group 1 (' not in human, human)
        # A clean input containing only one PNG makes no duplicate finding.
        single = base / 'single'
        single.mkdir()
        (single / 'unique.png').write_bytes(image)
        _, clean = report_v2(binary, single, ['scan', '.'], 0)
        require(clean['complete'] and clean['issues'] == [] and clean['duplicate_scan'] == {
            'complete': True, 'groups': [], 'bytes_read': 0, 'comparisons': 0}, clean)
        _, missing = report_v2(binary, base, ['scan', 'missing'], 2)
        require(not missing['complete'] and missing['duplicate_scan']['groups'] == [], missing)

    print('PASS: opt-in exact bytes, legal same-pixel metadata variants, sorted groups, v1, caps and no writes')


if __name__ == '__main__':
    main()
