"""Sealed, reference-selected files for a replacement node. No cluster files are imported."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat

if __package__:
    from .point import verify_refs, HEX, DAY_DIR, PART_NAME
    from .release import checksum, require
    from .signed_record import record
else:
    from point import verify_refs, HEX, DAY_DIR, PART_NAME
    from release import checksum, require
    from signed_record import record

AREAS = ('archive', 'reports', 'uploads')
ID = r'[A-Za-z0-9_-]{3,64}'
POINT = r'recon_[0-9]{8}T[0-9]{6}Z'
NAME = r'[a-z][a-z_0-9]{0,62}'


def selected(root, rows):
    verify_refs(root, rows)
    files = set()
    for row in rows:
        kind, key, _ = row.split('|')
        if kind == 'uploads':
            files.add('uploads/'+key)
            continue
        sub = ('reports' if kind == 'reports' else 'archive')+'/'+key
        folder = root/sub
        require(folder.is_dir() and folder.resolve(strict=True) == folder and
                all(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}', segment)
                    for segment in key.split('/')), 'unsafe directory name')
        if kind == 'reports':
            names = {'manifest.json','summary.json','control-totals.csv','differences.csv'}
        else:
            require(re.fullmatch(DAY_DIR+HEX, key), 'archive object')
            names = {'manifest.json'}
            if kind == 'archive':
                names.update(part['name'] for part in json.loads((folder/'manifest.json').read_bytes())['parts'])
            else:
                # verify_refs checks exact permitted contents, including malformed input.
                names.update(file.name for file in folder.iterdir())
            if (folder/'.uploaded').is_file():
                names.add('.uploaded')
            require(all(n in ('manifest.json','.uploaded') or re.fullmatch(PART_NAME,n)
                        for n in names), 'archive contents')
        require(all((folder/n).is_file() and not (folder/n).is_symlink() for n in names),
                'invalid selected object')
        files.update(sub+'/'+n for n in names)
    return files


def export_files(root, dest, rows):
    for area in AREAS:
        (dest/area).mkdir(mode=0o700)
    for key in sorted(selected(root, rows)):
        path = dest/key
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (root/key).open('rb') as src, path.open('xb') as out:
            shutil.copyfileobj(src, out, 1 << 20)
    verify_refs(dest, rows)


def inventory(root):
    out = {}
    for p in root.rglob('*'):
        mode = p.lstat().st_mode
        require(stat.S_ISDIR(mode) or stat.S_ISREG(mode), 'unsafe transfer entry')
        if stat.S_ISREG(mode) and p != root/'manifest.json':
            out[p.relative_to(root).as_posix()] = checksum(p)
    return out


def read_transfer(root, new, version, digest):
    manifest = root/'manifest.json'
    require(root.resolve(strict=True) == root and manifest.is_file() and not manifest.is_symlink(),
            'transfer digest path')
    # Parse the exact bytes covered by the independent transfer approval.
    raw=manifest.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==digest, 'transfer digest')
    meta=record(raw)
    require(type(meta.get('format')) is int and meta['format'] == 2 and
            type(meta.get('gate_version')) is int and
            0 < meta['gate_version'] < 2**63-1 and
            isinstance(meta.get('revoked_sessions_sha256'),str) and
            re.fullmatch(HEX,meta.get('revoked_sessions_sha256','')), 'transfer format or rebind evidence')
    require(meta['new'] == new and re.fullmatch(ID,new)
            and re.fullmatch(ID,meta['old']) and meta['old'] != new, 'transfer target')
    require(meta['version'] == version, 'transfer version')
    require(re.fullmatch(POINT,meta['point']) and re.fullmatch(ID,meta['prepared_by'])
            and re.fullmatch(HEX,meta['book']) and re.fullmatch(r'[0-9]{1,20}',meta['database']),
            'transfer identity')
    require(all(re.fullmatch(NAME,k) and type(v) is int and v >= 0 for k,v in meta['counts'].items())
            and all(re.fullmatch(NAME,k) and re.fullmatch(r'[0-9]+[|][tf]',v)
                    for k,v in meta['sequences'].items()), 'transfer relations')
    require(inventory(root) == meta['files'], 'transfer inventory mismatch')
    expected = selected(root,(root/'references').read_text().splitlines())
    expected.add('references')
    expected.update('data/'+k+'.bin' for k in meta['counts'])
    require(set(meta['files']) == expected, 'unexpected file in transfer')
    return meta


def restore_files(root, target, meta, uid=10001, gid=10001):
    """Only create missing, expected entries. Never replace an existing object."""
    wanted = {k for k in meta['files'] if k.split('/')[0] in AREAS}
    dirs = {str(parent) for k in wanted for parent in Path(k).parents}
    for area in AREAS:
        volume = target/area
        require(volume.resolve(strict=True) == volume
                and (volume/'.recon-instance').read_text().strip() == meta['new'], 'target identity')
        for path in volume.rglob('*'):
            key = path.relative_to(target).as_posix()
            st = path.lstat()
            if path == volume/'.recon-instance' and stat.S_ISREG(st.st_mode):
                continue
            if path == volume/'lost+found' and stat.S_ISDIR(st.st_mode) and not any(path.iterdir()):
                continue
            require((st.st_uid,st.st_gid) == (uid,gid) and
                    ((stat.S_ISDIR(st.st_mode) and key in dirs) or
                     (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and key in wanted and
                      checksum(path) == meta['files'][key])), 'occupied target volume')
    for key in sorted(wanted):
        dest = target/key
        base = target/dest.relative_to(target).parts[0]
        for parent in reversed(dest.parents):
            if parent.is_relative_to(base) and parent != base and not parent.exists():
                parent.mkdir(mode=0o700)
                os.chown(parent,uid,gid)
                parent.chmod(0o750)
        if not dest.exists():
            with (root/key).open('rb') as src, dest.open('xb') as out:
                shutil.copyfileobj(src,out,1 << 20)
                os.fchown(out.fileno(),uid,gid)
                os.fchmod(out.fileno(),0o440)
                out.flush()
                os.fsync(out.fileno())
        require(checksum(dest) == meta['files'][key], 'corrupt target file')
    for key in wanted:
        if key.startswith('reports/') and key.endswith('/manifest.json'):
            (target/key).parent.chmod(0o550)
    verify_refs(target,(root/'references').read_text().splitlines())
