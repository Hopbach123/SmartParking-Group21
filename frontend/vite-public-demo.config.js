import base from './vite-sensors.config.js';
export default {...base,server:{...base.server,port:5175,proxy:{
 '/api/v3-ext':'http://127.0.0.1:58004',
 '/ws/v3-ext':{target:'ws://127.0.0.1:58004',ws:true},
 '/api/v3':'http://127.0.0.1:58004',
 '/health':'http://127.0.0.1:58004',
 '/ws/v3':{target:'ws://127.0.0.1:58004',ws:true},
}}};
