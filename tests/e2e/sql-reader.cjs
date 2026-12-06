const fs=require('node:fs');
function readSnapshot(file,now=Date.now()){
 const snapshot=JSON.parse(fs.readFileSync(file));
 const at=Date.parse(snapshot.at),age=now-at;
 if(!Number.isFinite(at)||age<0||age>=3000)throw Error('Read-only SQL observer is stale/invalid; stop before authorizing work');
 return snapshot.data;
}
module.exports={readSnapshot};
