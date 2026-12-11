#!/usr/bin/env python3
"""Download one bounded public OSM map response, never overwrite a local snapshot."""
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCAL = HERE / 'local'
SETTINGS = json.loads((HERE / 'settings.json').read_text())
SOURCE = 'https://api.openstreetmap.org/api/0.6/map'


def main():
    LOCAL.mkdir(exist_ok=True)
    raw = LOCAL / 'yacuiba.osm'
    meta = LOCAL / 'source.json'
    if raw.exists() or meta.exists():
        raise SystemExit('Ya existe un snapshot o sus metadatos; conservarlos antes de repetir.')
    bbox = SETTINGS['source_bbox_wsen']
    url = SOURCE + '?bbox=' + ','.join(map(str, bbox))
    payload = subprocess.run(['curl', '--fail', '--silent', '--show-error',
                              '--max-time', '420', url], check=True, capture_output=True).stdout
    root = ET.fromstring(payload)
    if root.tag != 'osm' or not root.findall('way'):
        raise ValueError('No se recibió XML OSM con vías.')
    info = dict(source=url, bbox_wsen=bbox, utc=datetime.now(timezone.utc).isoformat(),
                license='ODbL 1.0', attribution='© OpenStreetMap contributors',
                copyright_url='https://www.openstreetmap.org/copyright',
                sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload),
                generator=root.get('generator'), osm_version=root.get('version'),
                elements={kind: len(root.findall(kind)) for kind in ('node', 'way', 'relation')})
    raw.write_bytes(payload)
    meta.write_text(json.dumps(info, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(info, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.stderr.decode(errors='replace')) from exc
