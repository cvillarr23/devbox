import {cpSync, mkdirSync} from 'node:fs';
mkdirSync('dist', {recursive: true});
for (const f of ['index.html', 'bench.js', 'tauri-host.js', 'main.js']) cpSync(f, 'dist/' + f);
cpSync('node_modules/@xterm/xterm/lib/xterm.js', 'dist/xterm.js');
cpSync('node_modules/@xterm/xterm/css/xterm.css', 'dist/xterm.css');
cpSync('node_modules/@xterm/addon-webgl/lib/addon-webgl.js', 'dist/addon-webgl.js');
