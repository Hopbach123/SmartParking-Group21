"""Actual HTTP OCR benchmark; expected text is never sent to the worker."""
import argparse
import hashlib
import json
import platform
from pathlib import Path
import statistics
import math
import sys
import time
import urllib.request
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from anpr_worker.samples import plate_image,png
from PIL import Image,ImageOps,ImageFilter

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--config',type=Path,default=Path('C:/SmartParking-ANPR/worker.secret.json'))
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--quick',action='store_true')
    p.add_argument('--held-out',action='store_true',help='Disjoint final corpus; never use these results to tune the engine')
    args=p.parse_args();args.out.mkdir(parents=True,exist_ok=False)
    cfg=json.loads(args.config.read_text(encoding='utf8'))
    def request(path,data=None):
        r=urllib.request.Request(cfg['worker_url']+path,data=data,headers={'X-SPV3-OCR-Key':cfg['worker_key'],'Content-Type':'application/octet-stream'})
        return json.load(urllib.request.urlopen(r,timeout=30))
    health=request('/health');cases=[]
    clear=['51A12345','59B112345'] if args.quick else ['51A12345','59B112345','30F67890','43C24680','76A54321','29B188888','60B223456','67C34567','92B145678','50H12345']
    if args.held_out:
        clear=['68A20467','15C50829','37F92640','88H40752','24B67190','61A35026','18C76942','75F90283','82A41657','40H87206',
               '38B135790','22B264802','47B197531','66B245679','93B112460','77B253791','34B178902','27B246791','65B113572','86B224690']
    for i,plate in enumerate(clear):
        two_lines=len(plate)==9
        cases.append((f'clear-{i}',plate_image(plate,two_lines=two_lines,nonce=i+73 if args.held_out else i),plate,False,'two-line' if two_lines else 'one-line'))
    cases.append(('no-plate',Image.new('RGB',(800,300),'white'),None,False,'invalid'))
    if not args.quick:
        transform_plate='72A50639' if args.held_out else '51A12345'
        base=plate_image(transform_plate,nonce=28)
        for angle in [90,180,270]:cases.append((f'rotate-{angle}',base.rotate(angle,expand=True),transform_plate,True,'rotation'))
        cases.extend([('horizontal',ImageOps.mirror(base),transform_plate,True,'flip'),('vertical',ImageOps.flip(base),transform_plate,True,'flip'),
                      ('occluded',Image.new('RGB',(800,300),'black'),None,True,'invalid')])
        if args.held_out:
            cases.extend([('blur',base.filter(ImageFilter.GaussianBlur(3)),transform_plate,True,'low-quality'),
                          ('low-contrast',ImageOps.autocontrast(base).point(lambda p:160+p//5),transform_plate,True,'low-quality')])
    results=[]
    for name,image,expected,recover,group in cases:
        data=png(image);(args.out/(name+'.png')).write_bytes(data)
        start=time.perf_counter();result=request('/recognize?recover='+str(recover).lower(),data)
        row=dict(case=name,group=group,expected=expected,result=result,http_time_ms=(time.perf_counter()-start)*1000,
                 exact_match=result['plate_normalized']==expected if expected else result['recognition_status']=='REJECTED',
                 image_sha256=hashlib.sha256(data).hexdigest())
        results.append(row)
        print(json.dumps(dict(case=name,expected=expected,actual=result['plate_normalized'],status=result['recognition_status'],ms=result['processing_time_ms'],exact=row['exact_match'])))
        (args.out/'results.json').write_text(json.dumps(dict(health=health,results=results),indent=2),encoding='utf8')
    def distance(a,b):
        previous=list(range(len(b)+1))
        for i,x in enumerate(a,1):
            row=[i]
            for j,y in enumerate(b,1):row.append(min(row[-1]+1,previous[j]+1,previous[j-1]+(x!=y)))
            previous=row
        return previous[-1]
    def stats(rows):
        times=sorted(r['result']['processing_time_ms'] for r in rows)
        return dict(cases=len(rows),exact_match=sum(r['exact_match'] for r in rows)/len(rows),
                    p50_ms=statistics.median(times),p95_ms=times[max(0,math.ceil(len(times)*.95)-1)],
                    rejection_rate=sum(r['result']['recognition_status']=='REJECTED' for r in rows)/len(rows))
    clear_rows=[r for r in results if r['group'] in ('one-line','two-line')];times=[r['result']['processing_time_ms'] for r in clear_rows]
    summary=dict(evidence='OCR_INFERENCE_EVIDENCE_SYNTHETIC_HELD_OUT' if args.held_out else 'OCR_INFERENCE_EVIDENCE_SYNTHETIC_CALIBRATION',cpu=platform.processor(),cases=len(results),
                 clear_exact_match=sum(r['exact_match'] for r in clear_rows)/len(clear_rows),
                 clear_character_accuracy=1-sum(distance(r['expected'],r['result']['plate_normalized'] or '') for r in clear_rows)/sum(len(r['expected']) for r in clear_rows),
                 clear_p50_ms=statistics.median(times),clear_p95_ms=sorted(times)[max(0,math.ceil(len(times)*.95)-1)],
                 invalid_acceptances=sum(r['result']['recognition_status']=='READY' for r in results if r['group']=='invalid'),
                 groups={g:stats([r for r in results if r['group']==g]) for g in sorted({r['group'] for r in results})},
                 health=health,physical_camera_verified=False)
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8');print(json.dumps(summary))
    raise SystemExit(0 if summary['clear_exact_match']>=.95 and summary['invalid_acceptances']==0 else 1)

if __name__=='__main__':main()
