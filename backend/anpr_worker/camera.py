"""One explicitly configured local camera capture, with a process deadline."""
import argparse
import json
from pathlib import Path
import sys
import cv2

def capture(config,gate):
    source=config.get('camera_sources',{}).get(gate)
    if not source or not source.get('enabled'):raise ValueError('CAMERA_NOT_CONFIGURED')
    index=source.get('index')
    if type(index) is not int or not 0<=index<=9 or source.get('kind') not in ('LIVE_CAMERA','VIRTUAL_CAMERA'):
        raise ValueError('INVALID_CAMERA_CONFIG')
    camera=cv2.VideoCapture(index,cv2.CAP_DSHOW)
    try:
        if not camera.isOpened():raise ValueError('CAMERA_OFFLINE')
        # Discard startup buffers; capture happens after the backend context check.
        frame=None
        for _ in range(3):
            ok,frame=camera.read()
            if not ok:raise ValueError('CAMERA_FRAME_UNAVAILABLE')
        roi=source.get('roi')
        if roi:
            if len(roi)!=4 or any(type(v) is not int or v<0 for v in roi):raise ValueError('INVALID_CAMERA_ROI')
            x,y,w,h=roi
            if w<40 or h<20 or x+w>frame.shape[1] or y+h>frame.shape[0]:raise ValueError('INVALID_CAMERA_ROI')
            frame=frame[y:y+h,x:x+w]
        ok,data=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,92])
        if not ok or data.size>2097152:raise ValueError('CAMERA_IMAGE_LIMIT')
        return data.tobytes()
    finally:camera.release()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--gate',choices=['ENTRY','EXIT'],required=True);a=p.parse_args()
    try:
        data=capture(json.loads(a.config.read_text(encoding='utf8')),a.gate)
        sys.stdout.buffer.write(data)
    except (ValueError,cv2.error):
        sys.stderr.write('CAMERA_CAPTURE_UNAVAILABLE\n');raise SystemExit(1)
