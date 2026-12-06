"""CPU OCR of pixels, without access to parking records or expected plates."""
import hashlib
import re
import time
import os
import json
from pathlib import Path

import cv2
import numpy as np

MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 8_000_000

def normalize(value):
    return re.sub(r'[ .\-\s]', '', value.upper())

def plate_candidate(value):
    # OCR acceptance scope: common numeric civilian plates. Other formats use
    # manual confirmation; this does not change the core parking normalizer.
    return bool(re.fullmatch(r'[0-9]{2}[A-Z]{1,2}[0-9]{4,6}', normalize(value)))

def decode(data):
    if not data or len(data) > MAX_BYTES:
        raise ValueError('IMAGE_SIZE_LIMIT')
    if not (data.startswith(b'\x89PNG\r\n\x1a\n') or data.startswith(b'\xff\xd8\xff')):
        raise ValueError('IMAGE_TYPE_UNSUPPORTED')
    # Read dimensions before allocating the decoded image.
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(data)) as im:
        if im.width < 40 or im.height < 20 or im.width * im.height > MAX_PIXELS:
            raise ValueError('IMAGE_DIMENSION_LIMIT')
        if getattr(im, 'n_frames', 1) != 1:
            raise ValueError('ANIMATED_IMAGE_UNSUPPORTED')
        im.verify()
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('IMAGE_DECODE_FAILED')
    return image

class Engine:
    def __init__(self, threads=2):
        from paddleocr import PaddleOCR
        start = time.perf_counter()
        cv2.setNumThreads(1)
        self.model = PaddleOCR(device='cpu', cpu_threads=threads, enable_mkldnn=False,
            text_detection_model_name='PP-OCRv5_mobile_det',
            text_recognition_model_name='en_PP-OCRv5_mobile_rec',
            text_det_limit_side_len=768, text_det_limit_type='max',
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False)
        manifest=json.loads(Path(__file__).with_name('models.json').read_text(encoding='utf8'))
        cache=Path(os.environ['PADDLE_PDX_CACHE_HOME'])/'official_models'
        for name,entry in manifest['models'].items():
            for filename,digest in entry['files'].items():
                if hashlib.sha256((cache/name/filename).read_bytes()).hexdigest()!=digest:
                    raise RuntimeError('OCR_MODEL_CHECKSUM_MISMATCH')
        self.initialization_ms = (time.perf_counter()-start)*1000
        start = time.perf_counter()
        list(self.model.predict(np.full((100, 320, 3), 255, dtype=np.uint8)))
        self.warmup_ms = (time.perf_counter()-start)*1000

    def _read(self, image):
        results = list(self.model.predict(image))
        lines = []
        for result in results:
            value = result.json
            if isinstance(value, str):
                import json
                value = json.loads(value)
            value = value.get('res', value)
            texts = value.get('rec_texts', [])
            scores = value.get('rec_scores', [])
            boxes = value.get('rec_polys', value.get('dt_polys', []))
            for text, score, box in zip(texts, scores, boxes):
                points = np.asarray(box, dtype=float)
                lines.append(dict(text=text, confidence=float(score),
                                  x=float(points[:, 0].min()), y=float(points[:, 1].min()),
                                  height=float(np.ptp(points[:, 1]))))
        lines.sort(key=lambda r: (r['y'], r['x']))
        candidates = []
        for line in lines:
            if plate_candidate(line['text']):
                candidates.append((line['text'], line['confidence']))
        for a, b in zip(lines, lines[1:]):
            # Only join a short upper plate line with a digit-only lower line.
            # No substitution of confusing characters and no database hints.
            if re.fullmatch(r'[0-9]{2}[A-Z]{1,2}[0-9]?', normalize(a['text'])) and re.fullmatch(r'[0-9]{4,5}', normalize(b['text'])):
                joined = a['text']+' '+b['text']
                if plate_candidate(joined):
                    candidates.append((joined, min(a['confidence'], b['confidence'])))
        return lines, candidates

    def recognize(self, data, recover=False):
        start = time.perf_counter()
        image = decode(data)
        variants = [(image, 0, False, False)]
        if recover:
            variants += [(cv2.rotate(image, cv2.ROTATE_180), 180, False, False),
                         (cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE), 90, False, False),
                         (cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE), 270, False, False),
                         (cv2.flip(image, 1), 0, True, False),
                         (cv2.flip(image, 0), 0, False, True)]
        accepted, seen, observations = {}, 0, []
        exhausted = False
        for img, angle, horizontal, vertical in variants:
            if seen and time.perf_counter()-start > 6:
                exhausted = True
                break
            lines, candidates = self._read(img)
            seen += 1
            observations.extend(lines)
            for raw, score in candidates:
                if score < .80:
                    continue
                key = normalize(raw)
                if key not in accepted or score > accepted[key]['ocr_confidence']:
                    accepted[key] = dict(plate_raw=raw, plate_normalized=key, ocr_confidence=score,
                        rotation_applied=angle, horizontal_flip_applied=horizontal,
                        vertical_flip_applied=vertical)
            # Fast path is the untransformed input. Recovery never forces the
            # result toward another plate; conflicting recovered candidates reject.
            if seen == 1 and len(accepted) == 1:
                break
        result = dict(recognition_status='REJECTED', failure_reason='NO_CONFIDENT_PLATE',
            plate_raw=None, plate_normalized=None, ocr_confidence=None,
            processing_time_ms=round((time.perf_counter()-start)*1000, 3),
            image_sha256=hashlib.sha256(data).hexdigest(), candidate_count=len(accepted),
            attempted_variants=seen, recovery_budget_exhausted=exhausted,
            detected_rotation=None, rotation_applied=0, horizontal_flip_applied=False, vertical_flip_applied=False,
            processing_level='FAST_PATH' if seen==1 else 'RECOVERY_SEARCH',
            engine='PaddleOCR', model='PP-OCRv5_mobile_det/en_PP-OCRv5_mobile_rec',
            lines=[dict(text=r['text'], confidence=r['confidence']) for r in observations])
        if len(accepted) == 1:
            result.update(next(iter(accepted.values())), recognition_status='READY', failure_reason=None)
        elif len(accepted) > 1:
            result['failure_reason'] = 'AMBIGUOUS_PLATES'
        return result
