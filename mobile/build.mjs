import {readFileSync,writeFileSync,readdirSync,mkdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('..',import.meta.url));
const dir=path.resolve(process.argv[2]||path.join(root,'mobile','build'));
const assets={};
const types={'.css':'text/css; charset=utf-8','.js':'application/javascript; charset=utf-8','.svg':'image/svg+xml','.woff2':'font/woff2','.ico':'image/x-icon'};
for(const f of readdirSync(path.join(root,'static'),{recursive:true})){
  const mime=types[path.extname(f)];
  if(!mime)continue;
  let bytes=readFileSync(path.join(root,'static',f));
  if(f.endsWith('katex.min.css')){
    bytes=Buffer.from(bytes.toString().replace(/(format\(["']?woff2["']?\)),[^;}]+/g,'$1'))
  }
  assets['/static/'+f.replaceAll('\\','/')]=[mime,bytes.toString('base64')];
}
const html=readFileSync(path.join(root,'static/index.html'),'utf8');
const code=readFileSync(path.join(root,'mobile/worker.mjs'),'utf8');
const output='const INDEX='+JSON.stringify(html)+';\nconst ASSETS='+JSON.stringify(assets)+';\n'+code;
mkdirSync(path.join(dir,'worker'),{recursive:true});
writeFileSync(path.join(dir,'worker/index.js'),output);
console.log('Built mobile worker',Object.keys(assets).length,'assets',Buffer.byteLength(output),'bytes');
