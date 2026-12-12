"""Loop effects as Portrait videos: a sequence of native frames played in a given order, as many whole
loops as fill about the length of a still video (so the Portrait's own repeat is seamless).
Same format as holo.encode: HEVC, 12 fps, each column doubled, 1:2 sample aspect."""
import math
import os
import subprocess
import tempfile

import holo


def encode_loop(pngs, order, fps, out_mp4, seconds=9.83, codec='safe'):
    """pngs: native frames; order: indices into pngs for one loop; fps: loop frames per second."""
    one = len(order) / float(fps)                     # seconds per loop
    n = max(1, int(math.ceil(seconds / one)))
    step = 1.0 / fps
    lines = []
    for _ in range(n):
        for k in order:
            lines += ["file '%s'" % pngs[k].replace('\\', '/').replace("'", r"'\''"), 'duration %.6f' % step]
    lines.append("file '%s'" % pngs[order[-1]].replace('\\', '/').replace("'", r"'\''"))   # concat ignores the last duration
    fd, lst = tempfile.mkstemp(suffix='.txt', dir=os.path.dirname(out_mp4) or None)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        cmd = [holo.FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst,
               '-t', '%.4f' % (n * one), '-vf', 'fps=12,scale=iw*2:ih:flags=neighbor,setsar=1/2'] + holo.CODECS[codec] + [
               '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out_mp4]
        subprocess.run(cmd, check=True, creationflags=0x08000000 if os.name == 'nt' else 0)
    finally:
        os.remove(lst)
