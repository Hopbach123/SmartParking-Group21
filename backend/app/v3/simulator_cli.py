import json,os,signal,threading
from pathlib import Path
from .mqtt_runtime import SimulatorTransport
def main():
 c=json.loads(Path(os.environ['SPV3_SIMULATOR_CONFIG']).read_text(encoding='utf-8-sig'))
 producer=SimulatorTransport(c['host'],c['port'],c['username'],c['password'],auto_drive=c.get('auto_drive',True),sensor_profile=c.get('sensor_profile'))
 stop=threading.Event()
 signal.signal(signal.SIGINT,lambda *args:stop.set());signal.signal(signal.SIGTERM,lambda *args:stop.set())
 producer.start()
 try:stop.wait()
 finally:producer.close()
if __name__=='__main__':main()
