"""Pixel/adapter boundaries; real model inference is benchmarked separately."""
import pytest
import numpy as np
from PIL import Image
from .engine import decode,normalize,plate_candidate,MAX_BYTES
from .samples import png
from .camera import capture

def test_image_validation_and_normalization():
    assert normalize('51a - 123.45')=='51A12345'
    assert normalize('3OF-678.90')=='3OF67890'  # Never guess O -> 0.
    assert plate_candidate('51A-123.45')
    assert not plate_candidate('HELLO WORLD')
    with pytest.raises(ValueError):decode(b'not image')
    with pytest.raises(ValueError):decode(b'x'*(MAX_BYTES+1))
    with pytest.raises(ValueError):decode(png(Image.new('RGB',(4000,2500),'white')))
    assert decode(png(Image.new('RGB',(200,100),'white'))).shape==(100,200,3)

def test_unregistered_camera_never_opens_device(monkeypatch):
    import cv2
    def forbidden(*args):raise AssertionError('Unregistered source must not open camera')
    monkeypatch.setattr(cv2,'VideoCapture',forbidden)
    with pytest.raises(ValueError,match='CAMERA_NOT_CONFIGURED'):capture({},'ENTRY')
    with pytest.raises(ValueError,match='INVALID_CAMERA_CONFIG'):
        capture({'camera_sources':{'ENTRY':{'enabled':True,'index':'http://untrusted.example','kind':'LIVE_CAMERA'}}},'ENTRY')

def test_registered_virtual_camera_roi_and_release(monkeypatch):
    import cv2
    class Fixture:
        released=False
        def isOpened(self):return True
        def read(self):return True,np.full((480,640,3),255,dtype=np.uint8)
        def release(self):self.released=True
    fixture=Fixture();monkeypatch.setattr(cv2,'VideoCapture',lambda *args:fixture)
    data=capture({'camera_sources':{'EXIT':{'enabled':True,'index':1,'kind':'VIRTUAL_CAMERA','roi':[10,20,300,150]}}},'EXIT')
    assert fixture.released and decode(data).shape==(150,300,3)
