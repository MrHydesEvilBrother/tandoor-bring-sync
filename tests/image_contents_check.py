"""Ensure ignored build-context canaries never enter any OCI image layer."""
import gzip
import sys
import tarfile


def check(path, marker):
    with tarfile.open(path) as stream:
        for member in stream:
            if member.isfile() and member.name.startswith('blobs/'):
                data = stream.extractfile(member).read()
                if data.startswith(b'\x1f\x8b'):
                    data = gzip.decompress(data)
                if marker.encode() in data:
                    raise AssertionError('Ignored secret/data build-context canary reached an image layer')
    print('PASS: no credential/database/key canaries in image layers')


if __name__ == '__main__':
    check(sys.argv[1], sys.argv[2])
