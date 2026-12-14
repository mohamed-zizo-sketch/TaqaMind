import { Agent, get } from 'node:https';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

// Closed loop, one authenticated analyst, no redirects, fixed loopback destination.
export async function exerciseReads(page, {org,factory}, root) {
  const cookies = await page.context().cookies('https://127.0.0.1:4199/api/v1/auth/session');
  const cookie = cookies.map(c=>c.name+'='+c.value).join('; ');
  if (!cookie || !cookies.some(c=>c.secure && c.httpOnly)) throw Error('Missing session');
  const agent = new Agent({keepAlive:true, maxSockets:16, ca:readFileSync(join(root,'ca.crt'))});
  const paths = {session:'/auth/session',datasets:'/organizations/'+org+'/factories/'+factory+'/datasets'};
  const samples = [];
  function read(route) {
    const start=performance.now();
    return new Promise(resolve=>{
      let done=false;
      function finish(status) {
        if(done)return;
        done=true;
        resolve({route,status,ms:performance.now()-start});
      }
      const request=get({host:'127.0.0.1',port:4199,agent,path:'/api/v1'+paths[route],
        headers:{cookie,Accept:'application/json'}}, res=>{
        res.resume();
        res.on('error',()=>finish(0));
        res.on('end',()=>finish(res.headers['content-type']?.includes('application/json')?res.statusCode:0));
      });
      request.setTimeout(15000,()=>request.destroy());
      request.on('error',()=>finish(0));
    });
  }
  try {
    for (const concurrency of [1,4,8,16]) {
      const start=performance.now();
      const rows=(await Promise.all(Array.from({length:concurrency},async(_,i)=>{
        const group=[];
        for(let j=0;j<128/concurrency;j++)group.push(await read((i+j)%2?'session':'datasets'));
        return group;
      }))).flat();
      const elapsed=performance.now()-start;
      const sorted=rows.map(r=>r.ms).sort((a,b)=>a-b);
      const percentile=q=>+sorted[Math.ceil(q*sorted.length)-1].toFixed(2);
      const summary={concurrency,count:rows.length,errors:rows.filter(r=>r.status!==200).length,
        p50:percentile(.50),p95:percentile(.95),p99:percentile(.99),rps:+(rows.length*1000/elapsed).toFixed(2)};
      console.log('READ_LOAD',JSON.stringify(summary));
      samples.push({summary,rows});
      if(summary.errors) throw Error('Read failure');
    }
  } finally {
    agent.destroy();
    writeFileSync(join(root,'read-load.json'),JSON.stringify(samples));
  }
}
