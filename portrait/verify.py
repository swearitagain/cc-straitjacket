"""Verify emitted PNGs and input hashes without touching game files."""
from pathlib import Path
import hashlib
import json
import numpy as np
from PIL import Image

root = Path(__file__).resolve().parent
audit = json.loads((root / 'audit.json').read_bytes())
assert audit['model'] == 'CC皮肤'
assert len(audit['files']) == 10
for path,expected in audit['inputs'].items():
    assert hashlib.sha256((root.parent / path).read_bytes()).hexdigest() == expected, path
for name,meta in audit['files'].items():
    path = root / 'dist' / name
    assert hashlib.sha256(path.read_bytes()).hexdigest() == meta['sha256'], name
    with Image.open(path) as im:
        assert im.format == 'PNG'
        assert list(im.size) == meta['size'] and im.mode == meta['mode']
        n, height = im.size
        assert n == height
        img = np.asarray(im.convert("RGBA"))
    # Check three portrait landmarks survive an inscribed circular crop.
    y,x = np.mgrid[:n,:n] / n
    inside = ((x-.5)**2 + (y-.5)**2 < .47**2) & (img[:,:,3] > 128)
    red = inside & (img[:,:,0]>130) & (img[:,:,1]<95) & (img[:,:,2]<130)
    gold = inside & (img[:,:,0]>190) & (img[:,:,1]>115) & (img[:,:,1]<222) & (img[:,:,2]<100)
    assert np.any(red & (x>.62) & (y<.48)), 'hair clip: '+name
    assert np.any(red & (y>.72)), 'brooch: '+name
    assert np.any(gold & (y>.41) & (y<.54)), 'eyes: '+name
    if meta['mode']=='RGBA':
        assert img[0,0,3] == 0 and img[n//2,n//2,3] == 255
    print('OK', name, meta['mode'], n)

