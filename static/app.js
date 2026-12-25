const $=id=>document.getElementById(id);
const mode=location.pathname;
document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.pathname===mode));
$('kiosk').hidden=mode!=='/';$('operator').hidden=mode!=='/operator';
if(mode==='/board'){$('title').textContent='Следите за вашим номером';$('subtitle').textContent='Когда появится ваш талон, пройдите к указанному окну.';}
if(mode==='/operator'){$('title').textContent='Рабочее место оператора';$('subtitle').textContent='Вызывайте посетителей по порядку и отмечайте результат обслуживания.';}
let state={tickets:[],services:{}};
function element(tag,text,cls){const e=document.createElement(tag);e.textContent=text;if(cls)e.className=cls;return e;}
async function api(path,data){const r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const body=await r.json();if(!r.ok)throw Error(body.error||'Ошибка сервера');return body;}
function draw(){
 $('windows').replaceChildren();
 for(let n=1;n<=2;n++){const t=state.tickets.find(t=>t.status==='serving'&&t.counter===n);const card=element('article','','window');card.append(element('p',`ОКНО ${n}`),element('strong',t?t.code:'Свободно'),element('p',t?state.services[t.service]:'Ожидаем следующего посетителя'));$('windows').append(card);}
 const waiting=state.tickets.filter(t=>t.status==='waiting');$('count').textContent=waiting.length;$('completed').textContent=state.completed_today;$('waiting').replaceChildren();
 waiting.forEach(t=>{const e=element('div',t.code,'wait');e.append(element('small',state.services[t.service]));$('waiting').append(e);});
 if(!waiting.length)$('waiting').append(element('p','Сейчас очередь свободна','empty'));
 $('login').hidden=!!state.authenticated;$('controls').hidden=!state.authenticated;
}
async function refresh(){try{state=await api('/api/state');draw();$('connection').textContent='Система работает';}catch(e){$('connection').textContent='Нет соединения';}}
async function action(button,fn){button.disabled=true;$('message').textContent='';try{await fn();await refresh();}catch(e){$('message').textContent=e.message;}finally{button.disabled=false;}}
document.querySelectorAll('[data-service]').forEach(b=>b.onclick=()=>action(b,async()=>{const t=await api('/api/tickets',{service:b.dataset.service});$('ticket').hidden=false;$('ticket-code').textContent=t.code;$('ticket-service').textContent=state.services[t.service];}));
$('login').onsubmit=e=>{e.preventDefault();action(e.submitter,async()=>{await api('/api/login',{password:$('password').value});$('password').value='';});};
$('logout').onclick=()=>action($('logout'),()=>api('/api/logout',{}));
$('next').onclick=()=>action($('next'),()=>api('/api/next',{counter:Number($('counter').value)}));
for(const status of ['done','skipped'])$(status).onclick=()=>action($(status),()=>api('/api/finish',{counter:Number($('counter').value),status}));
refresh();setInterval(refresh,3000);
