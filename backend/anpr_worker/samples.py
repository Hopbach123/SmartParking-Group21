"""Deterministic pixel fixtures. Ground truth stays in the benchmark caller."""
from io import BytesIO
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageOps,ImageFilter

def plate_image(plate,two_lines=False,nonce=0,font='arialbd.ttf'):
    image=Image.new('RGB',(1000,520 if two_lines else 280),'white')
    draw=ImageDraw.Draw(image)
    draw.rounded_rectangle((10,10,image.width-10,image.height-10),radius=20,outline='black',width=6)
    file=Path('C:/Windows/Fonts')/font
    face=ImageFont.truetype(str(file),150 if two_lines else 130)
    lines=[plate[:4],plate[4:]] if two_lines else [plate]
    for i,line in enumerate(lines):
        box=draw.textbbox((0,0),line,font=face)
        x=(image.width-(box[2]-box[0]))/2
        y=(40 if two_lines else 40)+i*210
        draw.text((x,y),line,fill='black',font=face)
    # Distinct capture pixels without transmitting a second channel of plate text.
    draw.rectangle((25,25,35,35),fill=(nonce%128,170+nonce%70,210))
    return image

def png(image):
    data=BytesIO();image.save(data,format='PNG');return data.getvalue()
