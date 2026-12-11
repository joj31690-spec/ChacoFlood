"""Immutable street-network artifacts and numerical result fields."""
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class UrbanOptions(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    width: Literal[.5,.7,.9] = .7
    dv: float = Field(.5, ge=.001, le=10)
    dx: float = Field(2, ge=.001, le=10)
    elevation: Literal['length','bilinear'] = 'length'
    limited_contacts: bool = True
    max_dt_s: float = Field(15, ge=.01, le=300)


def bundle(data, options):
    root = Path(os.environ.get('CHACOFLOOD_URBAN', data/'urban/generated'))
    suffix = str(round(options.width*100))
    try:
        m = json.loads((root/'manifest.json').read_text())
        if m['version'] != 1 or m['pilot']:
            raise ValueError('versión no compatible')
        files = {ext:(root/path,m['files'][path]) for ext,path in
                 [('txt',f'network-{suffix}.txt'),('geojson',f'geometry-{suffix}.geojson')]}
        if any(not p.is_file() for p,_ in files.values()):
            raise ValueError('faltan archivos de ancho')
        meta = dict(network=files['txt'][1], geometry=files['geojson'][1], terrain=m['terrain_sha256'],
                    osm=m['source']['sha256'], mask=hashlib.sha256(json.dumps(m['settings']['street_mask_wgs84']).encode()).hexdigest(),
                    version=m['version'], graph=m['variants'][suffix] if 'variants' in m else m['graph'])
        return meta, files
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(503,'La red vial local no está preparada. Ejecuta scripts/prepare_urban.py con los insumos validados.') from exc


def archive(results, source, digest, kind):
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise HTTPException(409,'Identidad vial inválida.')
    path = results/'.urban'/f'{digest}.{kind}'
    if source is not None and not path.exists():
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise HTTPException(409,'La huella del archivo vial no coincide con su manifiesto.')
        path.parent.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
            temp = Path(tmp.name)
            try:
                tmp.write(raw)
                tmp.flush()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    if not path.is_file():
        raise HTTPException(409,'Falta el archivo vial inmutable de esta ejecución.')
    return path


@lru_cache(maxsize=6)
def geometry(path, digest):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise HTTPException(409,'La huella de la geometría vial no coincide.')
    return json.loads(raw)


def numeric(out, name, count):
    path = out/f'{name}.f64'
    if not path.is_file():
        return None
    a = np.fromfile(path,dtype='<f8')
    if a.size != count or np.any(np.isinf(a)):
        raise HTTPException(409,'El campo vial guardado no coincide con la red.')
    return a


def json_array(a):
    return None if a is None else [float(v) if np.isfinite(v) else None for v in a]


def frame(out, result, i):
    n = result['urban']['controls']; e = result['urban']['links']
    return {k:json_array(numeric(out,f'road-{k}-{i}',e if k in ('q','gross') else n))
            for k in ('depth','volume','activity','q','gross','source0','source1','source2','source3')}


def event(out, info):
    return {k:json_array(numeric(out,f'road-{k}',info['controls'])) for k in ('peak','arrival','duration')}
