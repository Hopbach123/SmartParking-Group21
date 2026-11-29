import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
import {fileURLToPath} from 'node:url';
export default defineConfig({
 root:fileURLToPath(new URL('./v3-sensors',import.meta.url)),plugins:[react()],
 server:{host:'127.0.0.1',port:5174,strictPort:true,proxy:{'/api/v3-ext':'http://127.0.0.1:58003','/ws/v3-ext':{target:'ws://127.0.0.1:58003',ws:true},'/api/v3':'http://127.0.0.1:58003','/health':'http://127.0.0.1:58003','/ws/v3':{target:'ws://127.0.0.1:58003',ws:true}}},
 build:{outDir:'../dist-v3-sensors',emptyOutDir:true},
});
