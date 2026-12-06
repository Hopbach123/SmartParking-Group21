"""Authenticated loopback image worker; intentionally has no business credentials."""
import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import os
import base64
import subprocess
import sys
from datetime import datetime,timezone
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from .engine import Engine, MAX_BYTES

config = json.loads(Path(os.environ['SPV3_ANPR_CONFIG']).read_text(encoding='utf8'))
root = Path(config['storage_root'])
os.environ['PADDLE_PDX_CACHE_HOME'] = str(root/'models')
os.environ['PADDLE_HOME'] = str(root/'models')
os.environ['HF_HOME'] = str(root/'cache/huggingface')
os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
model = None
busy = asyncio.Semaphore(1)

@asynccontextmanager
async def lifespan(app):
    global model
    model = await asyncio.to_thread(Engine, config.get('cpu_threads', 2))
    yield

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

@app.middleware('http')
async def authentication(request, next_call):
    if not hmac.compare_digest(request.headers.get('X-SPV3-OCR-Key', ''), config['worker_key']):
        return JSONResponse({'error': 'WORKER_AUTH_REQUIRED'}, status_code=401)
    response = await next_call(request)
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.get('/health')
def health():
    return dict(status='READY' if model else 'STARTING', engine='PaddleOCR',
                model_initialization_ms=model.initialization_ms if model else None,
                warmup_ms=model.warmup_ms if model else None,
                business_database=False, mqtt_publish=False,
                camera_sources={gate:dict(configured=bool(config.get('camera_sources',{}).get(gate,{}).get('enabled')),
                    kind=config.get('camera_sources',{}).get(gate,{}).get('kind')) for gate in ['ENTRY','EXIT']})

@app.post('/capture/{gate}')
async def capture(gate:str):
    if gate not in ('ENTRY','EXIT'):
        return JSONResponse({'error':'INVALID_GATE'},status_code=422)
    source=config.get('camera_sources',{}).get(gate,{})
    if not source.get('enabled'):
        return JSONResponse({'error':'CAMERA_NOT_CONFIGURED'},status_code=409)
    if busy.locked():return JSONResponse({'error':'OCR_BUSY'},status_code=429)
    async with busy:
        try:
            command=[sys.executable,'-B',str(Path(__file__).with_name('camera.py')),'--config',os.environ['SPV3_ANPR_CONFIG'],'--gate',gate]
            result=await asyncio.to_thread(subprocess.run,command,capture_output=True,timeout=5)
            if result.returncode or not result.stdout.startswith(b'\xff\xd8\xff'):raise ValueError()
            return dict(image_base64=base64.b64encode(result.stdout).decode(),image_source=source['kind'],
                        captured_at=datetime.now(timezone.utc).isoformat(),source_reference='configured-camera-'+str(source['index']))
        except (subprocess.TimeoutExpired,ValueError):
            return JSONResponse({'error':'CAMERA_CAPTURE_UNAVAILABLE'},status_code=503)

@app.post('/recognize')
async def recognize(request: Request):
    if busy.locked():
        return JSONResponse({'error': 'OCR_BUSY'}, status_code=429)
    async with busy:
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                return JSONResponse({'error': 'IMAGE_SIZE_LIMIT'}, status_code=413)
        try:
            return await asyncio.to_thread(model.recognize, bytes(data), request.query_params.get('recover') == 'true')
        except (ValueError, OSError):
            return JSONResponse({'error': 'INVALID_IMAGE'}, status_code=422)
