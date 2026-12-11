r"""Samsung Portrait / Live Focus photos -> Looking Glass RGB-D files (photo | depth side by side,
near = white), using the depth the phone stored in each photo. Offline; nothing else is read.

    samsung-rgbd.bat photo.jpg                one photo
    samsung-rgbd.bat C:\Photos\Portrait        every .jpg in the folder
    samsung-rgbd.bat C:\Photos\2026*.jpg       a wildcard
Options:
    --sharp          use the unblurred copy the phone keeps (default: the phone's blurred photo)
    --out DIR        write there (default: next to each photo)
    --depth-only     write <name>_depth.jpg instead of <name>_rgbd.jpg
    --force          overwrite existing outputs
Photos without Samsung depth are skipped (listed at the end)."""
import argparse, glob, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sources  # noqa: E402


def expand(inputs):
    out = []
    for a in inputs:
        a = a.strip().strip('"')
        if os.path.isdir(a):
            out += sorted(os.path.join(a, f) for f in os.listdir(a) if f.lower().endswith(('.jpg', '.jpeg')))
        elif any(c in a for c in '*?['):
            out += sorted(glob.glob(a))
        else:
            out.append(a)
    return [p for p in out if not sources.kind_of(p) in ('rgbd', 'depth', 'quilt')]


def main():
    ap = argparse.ArgumentParser(description='Samsung Portrait photos -> Looking Glass RGB-D (offline).')
    ap.add_argument('inputs', nargs='+', help='photos, folders or wildcards')
    ap.add_argument('--sharp', action='store_true', help="the unblurred copy instead of the phone's blurred photo")
    ap.add_argument('--out', help='output folder (default: next to each photo)')
    ap.add_argument('--depth-only', action='store_true', help='write <name>_depth.jpg only')
    ap.add_argument('--force', action='store_true', help='overwrite existing outputs')
    a = ap.parse_args()
    from PIL import Image, ImageOps
    photos = expand(a.inputs)
    done, skipped, exists, failed = 0, [], 0, []
    for i, p in enumerate(photos, 1):
        if not os.path.isfile(p):
            failed.append((p, 'not found'))
            continue
        if not sources.has_samsung_depth(p):
            skipped.append(p)
            continue
        stem = os.path.splitext(os.path.basename(p))[0]
        folder = a.out or os.path.dirname(os.path.abspath(p))
        dest = os.path.join(folder, stem + ('_depth.jpg' if a.depth_only else '_rgbd.jpg'))
        if os.path.exists(dest) and not a.force:
            exists += 1
            print('[%d/%d] %s: already there (--force to redo)' % (i, len(photos), os.path.basename(dest)))
            continue
        try:
            photo, depth = sources.samsung_read(p)                 # unblurred photo, depth near = white
            if not a.sharp:
                photo = ImageOps.exif_transpose(Image.open(p)).convert('RGB')
                depth = depth.resize(photo.size, Image.BILINEAR)
            os.makedirs(folder, exist_ok=True)
            if a.depth_only:
                out = depth
            else:
                out = Image.new('RGB', (photo.width * 2, photo.height))
                out.paste(photo, (0, 0))
                out.paste(depth.convert('RGB'), (photo.width, 0))
            out.save(dest + '.tmp.jpg', quality=95)
            os.replace(dest + '.tmp.jpg', dest)
            done += 1
            print('[%d/%d] %s' % (i, len(photos), dest))
        except Exception as e:  # noqa: BLE001 - reported, the rest continue
            failed.append((p, str(e)))
    print('\n%d written, %d already there, %d without Samsung depth, %d failed' % (done, exists, len(skipped), len(failed)))
    for p in skipped[:20]:
        print('  no Samsung depth:', p)
    for p, e in failed:
        print('  FAILED:', p, '-', e)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
