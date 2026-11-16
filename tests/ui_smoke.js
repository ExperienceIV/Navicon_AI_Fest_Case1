// Rendering checks in SpiderMonkey (gjs). This is not a browser layout test.
const GLib=imports.gi.GLib;
function read(path){return new TextDecoder().decode(GLib.file_get_contents(path)[1]);}
const fixture=JSON.parse(read(ARGV[0]));
const nodes=new Map();
function node(id){if(!nodes.has(id))nodes.set(id,{id,value:'',dataset:{},innerHTML:'',textContent:'',hidden:false,open:false,disabled:false,scrollTop:0,selectionStart:0,classList:{toggle(){}},focus(){},setSelectionRange(){},addEventListener(){},showModal(){this.open=true;},close(){this.open=false;}});return nodes.get(id);}
node('#role').value='dispatcher';
const document={querySelector:node,querySelectorAll:()=>[],activeElement:null,body:{style:{}},addEventListener(){}};
const localStorage={getItem:()=>null,setItem(){}};
let source=read('dispatcher/static/app.js');
source=source.replace("refresh();setInterval(()=>{if(!$('#modal').open&&!busy)refresh();},3000);",'');
const checks=`
function assert(value,message){if(!value)throw new Error(message);}
data=fixture;
render();
assert($('#content').innerHTML.includes('Поток обращений'),'dispatcher queue');
for(const name of ['team','notifications','metrics','sources']){view=name;render();assert($('#content').innerHTML.length>100,'render '+name);}
view='queue';
for(const r of ['dispatcher','agent','author']){
 $('#role').value=r;$('#identity').value='demo-1';authorId='test-author';render();
 for(const t of data.tickets){selected=t.id;renderDrawer();assert($('#drawer').innerHTML.includes('Исходные сообщения'),'drawer '+r);assert(!$('#drawer').innerHTML.includes('<img src=x'),'unescaped HTML');}
 selected=null;
}
$('#role').value='agent';$('#identity').value='demo-1';
const assigned=data.tickets.find(t=>activeAssignment(t)?.agent_id==='demo-1');
assert(assigned,'accepted fixture');selected=assigned.id;renderDrawer();assert($('#drawer').innerHTML.includes('Начать работу'),'specialist action');
$('#role').value='author';authorId='test-author';const advice=data.tickets.find(t=>t.state==='advice_sent');selected=advice.id;renderDrawer();assert($('#drawer').innerHTML.includes('Не помогло'),'author feedback');
newTicket();assert($('#modal-body').innerHTML.includes('Не знаю'),'new ticket unknown scale');
editTicket(advice);assert($('#modal-body').innerHTML.includes('Причина исправления'),'edit reason');
editAgent(data.agents[0]);assert($('#modal-body').innerHTML.includes('Разрешённые компетенции'),'editable competencies');
demoSettings();assert($('#modal-body').innerHTML.includes('Импорт исходного XLSX'),'import UI');
return 'UI render smoke: 5 screens, 3 roles, drawers, forms and escaping OK';`;
const result=new Function('fixture','document','localStorage','fetch','setInterval','setTimeout','clearTimeout','crypto',source+checks)(fixture,document,localStorage,()=>{},()=>{},()=>{},()=>{},{randomUUID:()=> 'ui-test'});
print(result);
