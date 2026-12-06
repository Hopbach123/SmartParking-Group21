const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {readSnapshot}=require('./sql-reader.cjs');
test('accept current observation and fail closed at freshness boundary, invalid and future timestamps',()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'spv3-observer-regression-')),file=path.join(dir,'current.json');
 const now=Date.parse('2026-12-05T00:00:03Z');
 try{
  for(const [at,allowed] of [['2026-12-05T00:00:03Z',true],['2026-12-05T00:00:00.001Z',true],
   ['2026-12-05T00:00:00Z',false],['invalid',false],['2026-12-05T00:00:04Z',false]]){
   fs.writeFileSync(file,JSON.stringify({at,data:{value:42}}));
   if(allowed)assert.deepEqual(readSnapshot(file,now),{value:42});else assert.throws(()=>readSnapshot(file,now),/stop before authorizing/);
  }
 }finally{fs.rmSync(dir,{recursive:true});}
});
