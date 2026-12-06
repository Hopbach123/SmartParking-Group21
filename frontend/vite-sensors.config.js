import {defineConfig, loadEnv} from 'vite';
import react from '@vitejs/plugin-react';
import {fileURLToPath} from 'node:url';
const root = fileURLToPath(new URL('./v3-sensors', import.meta.url));

export function dashboardConfig(uiPort, defaultApiPort) {
 return defineConfig(({mode}) => {
  const local = loadEnv(mode, root, 'SPV3_');
  const configured = process.env.SPV3_API_PORT ?? local.SPV3_API_PORT;
  const apiPort = configured === undefined ? defaultApiPort : Number(configured);
  if (!Number.isInteger(apiPort) || apiPort < 1024 || apiPort > 65535) {
   throw new Error('SPV3_API_PORT must be a TCP port from 1024 to 65535');
  }
  const http = 'http://127.0.0.1:' + apiPort;
  const ws = {target:'ws://127.0.0.1:' + apiPort, ws:true};
  return {
   root, plugins:[react()],
   server:{host:'127.0.0.1', port:uiPort, strictPort:true,
    proxy:{'/api/v3-ext':http, '/ws/v3-ext':ws, '/api/v3':http, '/health':http, '/ws/v3':ws}},
   build:{outDir:'../dist-v3-sensors', emptyOutDir:true},
  };
 });
}

export default dashboardConfig(5174, 58003);
