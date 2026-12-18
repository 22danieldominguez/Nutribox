'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {Readable}=require('node:stream');
const path=require('node:path');
const {crearServidor}=require('../servidor');
const config={rutaHtml:path.resolve(__dirname,'../../NutriBox.html'),rutaDb:':memory:',tokens:{staff:'equipo',phone:'movil'},claveInterna:'demo'};
function abrir(t){
  const {servidor}=crearServidor(config);
  t.after(()=>servidor.emit('close'));
  return (token,body,url='/api',headers={})=>new Promise((resolve,reject)=>{
    const req=Readable.from(body===undefined?[]:[Buffer.from(JSON.stringify(body))]);
    Object.assign(req,{method:body===undefined?'GET':'POST',url,headers:{'x-demo':token,...headers}});
    const res={writeHead(code){this.code=code},end(b){try{resolve([this.code,JSON.parse(b)])}catch(e){reject(e)}}};
    servidor.emit('request',req,res);
  });
}
const packet={rev:0,key:'a',action:{type:'log',id:0,slot:0,choice:1,detail:'Pizza'}};
test('móvil limitado también tras escritura y reintento',async t=>{
  const pedir=abrir(t);
  for(const body of [undefined,packet,packet]){
    const [code,s]=await pedir('movil',body);
    assert.equal(code,200);assert.deepEqual(s.people.map(p=>p.id),[0]);assert.equal(s.rev,body?1:0);
  }
  assert.equal((await pedir('equipo'))[1].people.length,5);
  assert.equal((await pedir('equipo',packet))[0],409);
});
test('enlaces distintos y sin token en la URL',async t=>{
  assert.throws(()=>crearServidor({...config,tokens:{staff:'x',phone:'x'}}));
  const pedir=abrir(t);
  assert.equal((await pedir('',undefined,'/api?token=equipo'))[0],403);
  assert.equal((await pedir('movil',{...packet,action:{...packet.action,id:1}}))[0],400);
  assert.equal((await pedir('movil',{},'/api/cgm/demo'))[0],403);
});
test('eventos internos con validación y aislamiento',async t=>{
  const pedir=abrir(t),ruta='/interno/evento',h={'x-interno':'demo'};
  assert.equal((await pedir('',{},ruta))[0],403);
  for(const d of [null,{persona:7,texto:'x'},{persona:'1',texto:'x'}])assert.equal((await pedir('',d,ruta,h))[0],400);
  assert.equal((await pedir('',{persona:1,texto:'Ejemplo'},ruta,h))[0],200);
  assert.equal((await pedir('equipo'))[1].people[1].messages.at(-1).text,'Ejemplo');
  assert.equal((await pedir('movil'))[1].people[0].messages.length,0);
});
